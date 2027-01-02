"""``difference``: one epoch's L2 image minus its reference, SFFT published and ZOGY beside it.

It runs as ``rapidpipe job local|run|submit --stage
difference`` under :class:`rapidpipe.foundation.local.JobContext`:
``run(job)`` reads what its job's recorded inputs name, writes the files
and ``manifest.json`` under ``job.path`` and returns; the caller
publishes. The steps, each one a function in
``rapidpipe.science.difference``:

reformat and simple-model uncertainty -> SExtractor science catalog and
point-source FWHM -> SIP to PV and three SWarp resamplings of the
reference bundle -> PSF normalisation -> bkgest on the science image and
on the resampled reference -> the reference PSF measured from the
resampled reference's stars -> gain matching (``scalefacref``, x/y RMS and
medians) -> NaN replacement and artifact repair -> subpixel offset of the
reference by the medians -> ZOGY -> coverage mask, NaN restore, negation
-> difference uncertainty -> SExtractor and Photutils catalogs, positive
and negative. SFFT and the naive subtraction follow ZOGY (SFFT always, the
naive subtraction under
``[difference.naive_diffimage] naive_diffimage_flag``).
``[difference.zogy] run_zogy`` (shipped true) false skips ZOGY, its images and
catalogs; the manifest's ``zogy_source_counts``
is then null and ZOGY's two outcome bits are never set.
A differencer's SExtractor run that exits nonzero or writes no catalog sets
its sign's catalog-outcome bit in ``infobitssci`` and the job goes on; an
SFFT sign with no catalog reads no xsources (rapid_docs
decision-infobitssci-gate).
SFFT is the published differencer: only its positive difference image is
registered. A nonzero exit of either differencer
fails the job as any tool's does
(:class:`~rapidpipe.science.difference.tools.ToolFailed`), never a
fallback to the other.

The science noise (:mod:`rapidpipe.science.effective_gain`):
when the L2 file carries intake's ``GAINEFF`` and ``RDNOIEFF`` and an
``ERR`` HDU, the reformatted uncertainty image is the L2 err in DN/s
(:func:`~rapidpipe.science.difference.reformat.reformat_err_image_as_uncertainty_image`),
not the simple model, so the science catalog, the gain match's science
pass and ZOGY's inputs read it, and every difference uncertainty (ZOGY,
SFFT, naive) takes its source variance and the effective gain times
EXPTIME (:func:`~rapidpipe.science.difference.uncertainty.compute_diffimage_uncertainty`);
otherwise the simple model and ``[instrument] sca_gain``. The
background-subtracted science image and every difference image carry
``GAINEFF`` [e- per DN/s] and ``RDNOIEFF`` [e-], the comments naming their
source, and no image published carries ``GAIN`` or ``RDNOISE``, which
SExtractor would read as a gain and add the Poisson noise of its weight
map a second time.

When the L2 image or the reference carries the mark of injected sources,
``INJECTED``, every FITS file published carries it
(:mod:`rapidpipe.science.injection.mark`).

The DQ flags (rapid_docs decision difference-dq-flags): the
reformat step writes the L2 file's ``DQ``, every bit, padded to the
science grid, as ``<sci>_dqflags.fits``
(:func:`~rapidpipe.science.difference.reformat.write_dq_flag_image`; all
zero for a file without ``DQ``), and every difference-image SExtractor
run, both signs of ZOGY, SFFT and naive, takes it as ``FLAG_IMAGE`` with
``FLAG_TYPE`` OR. The catalogs carry
``IMAFLAGS_ISO`` and ``NIMAFLAGS_ISO``; ``xsources`` stores neither, and
the flag image is not uploaded.

Scope: ``{"expid", "sca", "fid"}``, the epoch's key without the dataset
(the run's). Settings: the run's ``[difference]`` table
(``rapidpipe/settings/base.toml``).

Inputs, every one an ``input`` row, read in one short transaction and
fetched with :func:`rapidpipe.foundation.prefix.get`:

- ``l2files``: exactly one, the epoch's key.
- ``refimages``: exactly one, of the scope's filter (an imported
  reference or one the reference stage made; the stage never cares
  which). Its coverage and uncertainty maps sit beside the mosaic, and
  its mosaic SExtractor catalog (``refimcatalogs`` cattype 1) gives the
  reference FWHM.
- ``psfs``: the science-image PSF (key ``kind`` ``science``) of the
  scope's filter and SCA; and, under ``[difference] reference_psf =
  "precomputed"`` or under ``"measured"`` with a ``reference_psf_set``
  named, the run's set's reference PSF of that filter and SCA (key
  ``{dataset, psf_set, fid, sca, kind: "reference"}``, :func:`psf_kinds`).

With ``[difference] reference_covered_fraction_min`` above 0 the job measures the
share of the frame where the resampled reference's coverage is above 0, before
anything is subtracted. Below the floor it ends there, exit 65, its reason the
share and the floor, which the loop reads as a refusal and no failure
(:func:`rapidpipe.foundation.loop.coverage_refused`); else the share is the
metric ``reference_covered_fraction``, which the gate's bit 13 reads.

``[difference] reference_psf`` chooses the reference PSF the differencers
get, written as ``refimage_psf.fits``. ``"measured"`` (the base): ZOGY needs
the PSF of the image it is given, the reference after the per-epoch SWarp
resample, so the job measures it there
(:func:`rapidpipe.science.difference.refpsf.measure`, after the reference
background subtraction, on pixels finite and covered at
``post_zogy_keep_diffimg_lower_cov_map_thresh``). Any measurement error
(``refpsf: N stars, 10 needed`` or another) falls back to the set's row
when the run names a ``reference_psf_set`` and to the science PSF when it
names none. A fallback whose file fails its checks fails the job
with exit 65, both errors logged and in the reason. The PSF is measured
under every mode, since its failure is ``infobitssci`` bit 12; under
``"science"`` and ``"precomputed"`` the measurement is used for nothing else. ``"precomputed"``
reads the set's row: its ``filename`` fetched, its MD5 checked against
``checksum``, its stamp an odd square the science PSF's size, normalised
(:func:`_precomputed_psf`); a missing or mismatched file exits 65.
``"science"`` (the GBTDS overlay's) writes the science PSF. Whenever nothing was measured, the reference PSF's star metrics
are absent and the residual, ring and registration stars are the
reference mosaic's SExtractor catalog mapped onto the science grid
(:func:`_catalog_stars`) instead of the measurement's finder. The
manifest's ``refpsf`` records the mode, and with a set the set's name, the
``psfs`` row used (``psfid``, ``filename``, ``checksum``) and, for
``"measured"``, ``fallback`` (with ``fallback_psf``, ``set`` or ``science``); under every
mode ``measure_error``, and under ``"science"`` and ``"precomputed"`` the measurement's
``measured_stars`` and ``measured_sigma_px``; and under every mode ``measurement``, the
measurement's numbers (:func:`refpsf_numbers`), which ``diffimmeta`` holds and
``infobitssci`` bits 18 to 21 grade (rapid_docs
decision-infobitssci-refpsf-bits). The base measures because the resample widens the PSF: on SOC simulation r00342 (F146, SCA 8) the
resampled reference's stars were 15% wider than the science ePSF
(rapid_docs decision-reference-psf-measured).

Outputs under ``job.path``. ``[paths] work_subdirectory`` holds the
published files (:func:`trim`; rapid_docs ``decisions.md``): SFFT's positive difference image,
its uncertainty, its mask (the resampled reference coverage map it is masked with), the
positive and negative PSF-fit catalogs of SFFT and of ZOGY
(``*_psfcat[_negative].parquet``, uncapped; all but SFFT's two are
diagnostics, read by no stage; SFFT's two carry ``sumrat``,
``nneg`` and ``nbad`` on every source, :mod:`rapidpipe.science.difference.columns`,
each catalog measured on the image its sources are positive in), and the packet
stage's other reads beside the difference image, SFFT's difference PSF (forced photometry), the background-subtracted science
image (forced photometry and the science cutout) and the resampled
gain-matched reference (the template cutout), and the reference PSF the
differencers got (``refimage_psf.fits``). Beside them, the intermediate products: the
L2 science image, the reformatted science image and its uncertainty, its
PV-header copy, the resampled reference and uncertainty before gain
matching, the gain-matched uncertainty, the normalized science PSF, the
gain-match SExtractor catalogs, SFFT's solution and negative images (and
cross-convolved pair), ZOGY's masked difference, uncertainty, PSF and
S_corr with their negatives, the naive masked images and uncertainty, and
every differencer's SExtractor text catalogs and Photutils text, finder and
residual files, and the science image's error meshes
(``bkg_subbed_science_image_errmesh.fits``,
:func:`rapidpipe.science.alerts.forced.science_error_meshes`: its
``Background2D`` background and rms meshes, made once from the published
file, so the packet stage computes the science image's error at its
positions without the whole image). That science image is NaN at
every masked pixel: the 0.0 the differencers are given there
(``repair.replace_nans_with_value``) is not published. The gain-matched reference
is NaN wherever its coverage is below the difference images' threshold. The
packet stage's forced
inputs, the difference image, its uncertainty and the background-subtracted
science image, and the error meshes are published plain (``.fits``), so
forced photometry reads only the rows about its positions (the
step takes 2.838 s an image read whole and gzipped, 1.452 read in part, the
same measurements bit for bit); every other FITS file is gzipped
(``.fits.gz``, level 1, as the intake's) and its original removed. The
manifest's ``difference.published.files`` lists every kept name, which the
packet stage reads the neighbours' names from. The rest (input copies, SWarp weights,
bkgest scratch, unmasked differences, SFFT's segmentation maps, the science
SExtractor catalog) is removed. The SFFT SExtractor catalogs carry the xsources'
extra columns appended (:func:`_xsources_columns`). Declared tables: ``diffimages`` (one
row, SFFT's positive difference image, ``filename`` the plain ``.fits``; ``pid`` is drawn from the
table's identity sequence so the sources can carry it; ``infobitssci`` is
the difference's grade, the catalog-outcome bits and
:func:`rapidpipe.foundation.gate.grade`'s bits 6 to 21 against the run's
``[gate]`` thresholds, which the quality gate reads (rapid_docs
decision-infobitssci-gate), ``infobitsref`` the reference's infobits; the
job computes its quality metrics before the trim gzips its products, so the
grade is set before the row is written and stamped, with ``DBPID``,
``JOBID`` and the ``BITnnVAL`` cards, defined in ``cdf/infobitssci.txt``, into the published image's header:
:func:`stamp_infobits`)
and ``sources`` (SFFT's positive and negative PSF-fit catalogs, each through
:func:`rapidpipe.science.load.catalogs.source_set` with its sign as
``isdiffpos``, the negatives' ``sid`` numbered after the positive
catalog's ids, through the database prefilter first
(``[difference.sources_database_prefilter]``, apart from the xsources'
``[difference.xsources_database_prefilter]``), then, per sign, capped at
``max_sources``, shipped -1, no cap; the quality metrics are the
positive sources', with ``n_sources_negative`` and
``n_candidates_negative`` beside them; a source in a bright reference source's footprint
carries :data:`rapidpipe.products.diffimage.SOURCE_FLAG_BRIGHT_FOOTPRINT`
in ``flags``, informational, nothing dropped: :func:`flag_bright_footprint`),
``[difference] skip_loading_sources_records = true`` declares the set with no
rows (its binding still opens; nothing is associated, and the quality metrics
are still the computed set's);
``xsources`` (every source
of SFFT's positive and negative SExtractor catalogs that the edge cut and the
xsources' prefilter keep, uncapped, with the extra columns measured on
those sources, both signs scored by RuBR-AT: :func:`xsources_set`,
:mod:`rapidpipe.science.difference.xsources`; a child of the source set,
official with it; the database takes those that can trigger or be matched,
:func:`~rapidpipe.science.difference.xsources.database_rows`, the file holds
every one),
``xsource_scores``, when ``[difference] scorers`` names any (one row for each
xsource the database takes and each scorer, the same scores a column each of
``xsources.parquet`` on every row: :mod:`rapidpipe.science.difference.scorers`),
``objects`` and ``memberships`` (the association, :func:`associate`:
the job reads its dataset's objects of every run in its sources'
fields and their neighbours as they stand, records that read in the manifest's
``reads``, matches its sources in memory, each founding in its own field
wherever on the image it falls (the field rule, rapid_docs
decision-association-by-source-field),
and publishes the objects it founded and its memberships, which the
publisher reconciles under the touched fields' locks against those founded
since the read when the job founded any, and loads with no lock and no
reconcile when it founded none, :mod:`rapidpipe.foundation.catalog`), and
``xobjects`` and ``xmemberships`` (:func:`xassociate`: the same over the
xsources, reconciled the same way under the manifest's ``xcatalog``), and
``diffimmeta`` (one row, the gain match's and catalogs' numbers with the quality gate's
beside them: :func:`diffimmeta_row`, rapid_docs decision-diffimmeta).
The manifest records the gain-matching and
catalog measurements under ``difference``, the reference PSF's
measurement under ``difference.refpsf``, and ``metrics``, one flat dict of
named numbers (``refpsf_sigma_px`` and ``sci_psf_sigma_px``, the two
stamps' second-moment sigma within 4 px, px; ``refpsf_stars``, the stars
built from; ``psf_centroid_offset_x_px`` and ``_y_px``, the reference
stamp's centroid minus the science stamp's, px: their relative centring
is what ZOGY sees; ``psf_centroid_offset_radial_px``, their quadrature
sum; ``ref_sigma_px``, the median second-moment sigma of
the stars the reference PSF was built from, on the resampled reference,
px, and ``ref_sci_sigma_ratio``, it over ``sci_psf_sigma_px``;
``noise_correlation``, the published difference's 4 x 4 block-mean
sigma times 4 over its pixel sigma, both clipped, 1 for white noise,
absent when the image has too few full blocks,
:func:`rapidpipe.science.difference.noise.noise_correlation`; and
:mod:`rapidpipe.science.difference.metrics`' registration offset, core
and ring fractions, usable fraction and source counts, ``n_candidates``
before the cap and ``n_sources`` after it, the bright footprint's
``n_in_bright_footprint`` and ``bright_footprint_fraction``; ``scalefacref``,
the gain match's scale applied to the reference; ``sci_star_sigma_px``, the
median second-moment sigma of the registration stars on the
background-subtracted science image, and ``sci_star_psf_sigma_ratio``, it
over ``sci_psf_sigma_px``; and the
uncapped catalog's ``n_sources_near_bright_px`` and
``n_sources_ring_snr_gt20``, and the xsources' ``n_xsources_read_positive``
and ``n_xsources_snr_gt20``, which bit 15 reads, defined there; ``registration_px``, the
registration offset's magnitude; the science image's ``sciimage_gmedian``,
``sciimage_gdatascale``, ``sciimage_percentpixsat``, ``sciimage_fwhm`` and
``sciimage_maglim``, and ``infobitssci`` (:func:`science_image_numbers`); the job's seconds by step,
wall clock: ``refpsf_s``, the reference PSF's measurement (or the science
PSF's or the set's copy); ``pixel_columns_s``, the
pixel columns of both SFFT catalogs; ``rb_s``, the real/bogus calls on both
SFFT PSF-fit catalogs; ``xsources_s``, the xsources' extra columns and
their real/bogus scores, both signs; the classifier's session and its four
calls (``rb_psf_positive``, ``rb_psf_negative``, ``rb_xs_positive``,
``rb_xs_negative``; :func:`rb_metrics`): ``rb_vcpus``, the job's vCPUs it
runs on, ``rb_vcpus_from_ecs`` 1 where that count is Batch's,
``rb_intra_op_threads``, ``rb_inter_op_threads``,
``rb_graph_optimization_level``, ``rb_sequential`` and ``rb_batch_size``;
per call ``<call>_rows``, the sources fed to the model, ``<call>_runs``,
its session ``run`` calls (every batch ``rb_batch_size`` rows but the
last), ``<call>_ort_s``, the seconds in them, and ``<call>_s``, the call's
wall clock; ``rb_score_ms``, the four calls' wall clock per scored source,
and ``rb_ort_ms``, the session's per row; ``sci_error_meshes_s``, the science
image's error meshes made and written; ``gzip_s``, the trim, the published
images gzipped and the rest removed (the SFFT solve and the catalogs are
not timed); ``n_objects_read``,
``n_objects_founded``, ``n_memberships`` and ``n_sources_out_of_field``,
the accepted sources outside the image's own field, the association's;
``n_xobjects_read``, ``n_xobjects_founded`` and ``n_xmemberships``, the
xsources' cross-match's). The
residual stars' positions sit beside them as ``difference.residual_stars``
for a reader's gallery. A metric the job cannot make is absent.

Determinism: on identical inputs the stage writes identical pixels and
rows (FITS ``DATE`` cards and the bkgest tables' time stamps aside) when
``[statistics] clip_correction_seed`` is non-negative, as the shipped
settings have it. An unseeded clipping-correction draw (negative)
moves every clipped standard deviation by about 3e-4 and the source count
by a few (foundation/determinism).

Choices to know (difference page): ZOGY's PSF-fit catalogs are kept under the prefix as
diagnostics (all three differencers
run, for the outcome bits and the diagnostics, unless ``run_zogy`` or
``naive_diffimage_flag`` is false); the naive subtraction's
Photutils PSF-fit catalogs are not made (its image, uncertainty and
SExtractor catalogs are), so its two outcome bits
are never set (decisions page; with all three differencers' PSF-fit
catalogs a RimTimSim F213 difference took 28 to 72 min on one vCPU, most of
it in them); a missing SFFT positive
PSF-fit catalog publishes an empty source set. The science-image and difference-image
SExtractor catalogs take ``MAG_ZEROPOINT`` from the reformatted science
image's ``ZPTMAG`` at run time (:func:`with_catalog_zero_point`), where
the settings tables leave it 0; the gain-match
runs keep the table's 0, because gain matching adds the zero point itself.

This module may import ``rapidpipe.products``, ``rapidpipe.db``,
``rapidpipe.foundation`` and ``rapidpipe.science``; never another stage,
``rapidpipe.launch`` or ``rapidpipe.cli``.
"""

from __future__ import annotations

import gzip
import hashlib
import logging
import math
import os
import shutil
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
from astropy.io import fits
from astropy.wcs import WCS

from rapidpipe.exitcodes import CommandExit, ExitCode
from rapidpipe.foundation import gate
from rapidpipe.foundation.local import JobContext
from rapidpipe.foundation.prefix import get
from rapidpipe.foundation.steps import step
from rapidpipe.products.diffimage import (
    DEFINITIONS_FILE, INFORMATIONAL_SOURCE_FLAGS, SOURCE_FLAG_BRIGHT_FOOTPRINT, catalog_outcome_bit, infobitssci_cards)
from rapidpipe.science import effective_gain, limmag, psfmodel
from rapidpipe.science.alerts import forced
from rapidpipe.science.crossmatch.memory import associate_epoch
from rapidpipe.science.crossmatch.xsources import accepted as accepted_xsources, xassociate_epoch
from rapidpipe.science.difference import (
    background,
    columns,
    gainmatch,
    masking,
    naive,
    noise,
    offsets,
    metrics as quality,
    psf,
    psfcat,
    realbogus,
    reformat,
    refpsf,
    rendered,
    repair,
    resample,
    scorers,
    sextractor,
    sfft,
    statistics,
    uncertainty,
    xsources,
    zogy,
)
from rapidpipe.science.difference.fitsops import scale_image_data
from rapidpipe.science.injection import mark as injection_mark
from rapidpipe.science.difference.tools import ToolFailed, ToolRunner
from rapidpipe.science.intake import gzip_file
from rapidpipe.science.load.catalogs import source_set, sources_prefilter
from rapidpipe.science.spatial import (field_center, field_neighbours, healpix_indexes,
                                       image_centre_and_corners, sky_cells, tessellation_field)

logger = logging.getLogger(__name__)

#: `refimcatalogs.cattype` of the reference mosaic's SExtractor catalog.
REFERENCE_CATALOG_TYPE = 1
#: The status of a difference image the stage finished.
STATUS_GOOD = 1
#: The ``[difference] reference_psf`` modes.
REFERENCE_PSF_MODES = ("measured", "science", "precomputed")
#: The reference PSF's file name in the work directory, whichever mode made it.
REFERENCE_PSF_NAME = "refimage_psf.fits"
#: The gzip level of the published FITS files, the intake's.
GZIP_LEVEL = 1
#: The reference mosaic catalog's columns the job reads: position, flux, the footprint's aperture S/N.
REFERENCE_CATALOG_COLUMNS = ["ALPHAWIN_J2000", "DELTAWIN_J2000", "FLUX_AUTO", "FLUX_APER_4",
                             "FLUXERR_APER_4"]

#: The fields' objects of the job's dataset as they stand: every published difference job's founded
#: ones, of every run. The fields' sky cells, named as values, keep the read to
#: their pieces of the table (schema.sql, "The pieces of the divided tables").
OBJECTS_SQL = ("SELECT o.job, o.aid, o.field, o.ra0, o.dec0 FROM objects o"
               " WHERE o.cell = ANY(%s::integer[]) AND o.field = ANY(%s::integer[]) AND o.dataset = %s")

OBJECTS_SCHEMA = pa.schema([
    ("aid", pa.int64()), ("dataset", pa.string()), ("field", pa.int32()),
    ("ra0", pa.float64()), ("dec0", pa.float64()),
])
MEMBERSHIPS_SCHEMA = pa.schema([
    ("object_job", pa.int64()), ("aid", pa.int64()), ("field", pa.int32()), ("source_job", pa.int64()),
    ("sid", pa.int64()),
    ("dra", pa.float64()), ("ddec", pa.float64()), ("flux", pa.float64()),
])

#: The fields' xobjects of the job's dataset as they stand, of every run, read likewise.
XOBJECTS_SQL = ("SELECT o.job, o.xaid, o.field, o.ra0, o.dec0 FROM xobjects o"
                " WHERE o.cell = ANY(%s::integer[]) AND o.field = ANY(%s::integer[]) AND o.dataset = %s")

XOBJECTS_SCHEMA = pa.schema([
    ("xaid", pa.int64()), ("dataset", pa.string()), ("field", pa.int32()),
    ("ra0", pa.float64()), ("dec0", pa.float64()), ("flux0", pa.float32()),
])
XMEMBERSHIPS_SCHEMA = pa.schema([
    ("object_job", pa.int64()), ("xaid", pa.int64()), ("field", pa.int32()), ("source_job", pa.int64()),
    ("xsid", pa.int64()), ("dra", pa.float64()), ("ddec", pa.float64()), ("flux", pa.float64()),
])

DIFFIMAGES_SCHEMA = pa.schema([
    ("pid", pa.int32()), ("dataset", pa.string()), ("expid", pa.int32()), ("sca", pa.int16()),
    ("fid", pa.int16()), ("rid", pa.int32()), ("rfid", pa.int32()), ("field", pa.int32()),
    ("jd", pa.float64()),
    *((f"{c}{n}", pa.float64()) for n in range(5) for c in ("ra", "dec")),
    ("infobitssci", pa.int32()), ("infobitsref", pa.int32()), ("filename", pa.string()),
    ("checksum", pa.string()), ("status", pa.int16()),
])
#: The ``diffimmeta`` columns and types (schema.sql): the difference's own numbers, then the quality gate's.
DIFFIMMETA_SCHEMA = pa.schema([
    ("pid", pa.int32()), ("nsexcatsources", pa.int32()), ("scalefacref", pa.float32()),
    ("dxrmsfin", pa.float32()), ("dyrmsfin", pa.float32()), ("dxmedianfin", pa.float32()),
    ("dymedianfin", pa.float32()), ("field", pa.int32()), ("hp6", pa.int32()), ("hp9", pa.int32()),
    ("fid", pa.int16()), ("sca", pa.int16()), ("n_xsources_read_positive", pa.int32()),
    ("n_xsources_prefiltered", pa.int32()), ("n_xsources_snr_gt20", pa.int32()),
    ("usable_fraction", pa.float32()), ("registration_px", pa.float32()),
    ("core_fraction", pa.float32()), ("ring_fraction", pa.float32()),
    ("sciimage_gmedian", pa.float32()), ("sciimage_gdatascale", pa.float32()),
    ("sciimage_percentpixsat", pa.float32()), ("sciimage_fwhm", pa.float32()),
    ("refpsf_stars", pa.int32()), ("refpsf_sigma_px", pa.float32()), ("ref_sigma_px", pa.float32()),
    ("sci_psf_sigma_px", pa.float32()), ("ref_sci_sigma_ratio", pa.float32()),
    ("psf_centroid_offset_x_px", pa.float32()), ("psf_centroid_offset_y_px", pa.float32()),
    ("psf_centroid_offset_radial_px", pa.float32()), ("sci_star_sigma_px", pa.float32()),
    ("ref_sci_added_variance_px2", pa.float32()),
])

#: The resampled reference's PSF measurement in ``diffimmeta`` (:func:`refpsf_numbers`).
REFPSF_NUMBERS = ("refpsf_stars", "refpsf_sigma_px", "ref_sigma_px", "sci_psf_sigma_px",
                  "ref_sci_sigma_ratio", "psf_centroid_offset_x_px", "psf_centroid_offset_y_px",
                  "psf_centroid_offset_radial_px", "sci_star_sigma_px", "ref_sci_added_variance_px2")


def _fetch_rb_model(rubrat: dict[str, Any]) -> realbogus.Model:
    """The real/bogus model at ``[difference.rubrat]``'s prefix, fetched and verified."""
    return realbogus.fetch_model(realbogus.model_prefix(rubrat), rubrat, get)


def _load_rb_classifier(model: realbogus.Model, rubrat: dict[str, Any]):
    """The real/bogus classifier on the fetched model's files, loaded once for the job."""
    return realbogus.load_classifier(model.files["model"], model.files["feats_scaler"],
                                     model.files["threshold_json"], rubrat["survey_id"],
                                     rubrat["batch_size"])


def _fetch_scorers(settings: dict[str, Any]) -> list[scorers.Scorer]:
    """The scorers ``[difference] scorers`` names, their weights fetched and verified."""
    return scorers.fetch(settings, get)


@dataclass
class Toolkit:
    """The stage's boundary with external software; a test replaces :func:`toolkit`.

    ``runner`` runs SExtractor, SWarp, bkgest, py_zogy.py and SFFT;
    ``sip_to_pv`` rewrites a FITS header's SIP distortion as PV in place;
    ``psf_catalog`` makes one Photutils catalog
    (:func:`rapidpipe.science.difference.psfcat.psf_catalog`'s signature);
    ``reference_psf`` measures the reference PSF
    (:func:`rapidpipe.science.difference.refpsf.measure`'s signature);
    ``rb_model`` fetches the real/bogus model (:func:`_fetch_rb_model`) and
    ``rb_classifier`` loads its classifier (:func:`_load_rb_classifier`);
    ``scorers`` fetches the run's other scorers (:func:`_fetch_scorers`).
    """

    runner: Any = field(default_factory=ToolRunner)
    sip_to_pv: Callable = resample._default_sip_to_pv
    psf_catalog: Callable = psfcat.psf_catalog
    reference_psf: Callable = refpsf.measure
    rb_model: Callable = _fetch_rb_model
    rb_classifier: Callable = _load_rb_classifier
    scorers: Callable = _fetch_scorers


def toolkit() -> Toolkit:
    return Toolkit()


# ----------------------------------------------------------------------
# Settings
# ----------------------------------------------------------------------


def check_settings(settings: dict[str, Any]) -> None:
    """Validate the ``[difference]`` table; every problem is a ``ValueError``."""
    _zero_point_override(settings)
    sources_prefilter(settings)
    scorers.named(settings)
    skip = settings.get("skip_loading_sources_records", False)
    if not isinstance(skip, bool):
        raise ValueError(f"[difference] skip_loading_sources_records must be true or false, got {skip!r}")
    cap = settings.get("max_sources", -1)
    if not isinstance(cap, int) or isinstance(cap, bool) or cap < -1:
        raise ValueError(f"[difference] max_sources must be -1 (no cap) or a non-negative integer, "
                         f"got {cap!r}")
    mode, psf_set = settings["reference_psf"], settings.get("reference_psf_set", "")
    if mode not in REFERENCE_PSF_MODES:
        raise ValueError(f"[difference] reference_psf is {mode!r}, not one of {REFERENCE_PSF_MODES}")
    if not isinstance(psf_set, str):
        raise ValueError(f"[difference] reference_psf_set must be a set's name, got {psf_set!r}")
    if mode == "precomputed" and not psf_set:
        raise ValueError('[difference] reference_psf = "precomputed" names no reference_psf_set')


def covered_share(coverage_map: Path, settings: dict[str, Any]) -> dict[str, float]:
    """The metric ``reference_covered_fraction`` of the resampled ``coverage_map``, exit 65 when it is below
    ``[difference] reference_covered_fraction_min``; nothing measured without that floor."""
    floor = float(settings.get("reference_covered_fraction_min", 0.0))
    if not floor:
        return {}
    share = background.covered_fraction(coverage_map)
    if share < floor:
        # Worded as the reference stage's: loop.COVERAGE_REFUSAL reads it.
        raise _rejected(f"measured coverage {share:.6f} < {floor} of the frame, by the resampled reference")
    return {"reference_covered_fraction": share}


def take_render(settings: dict[str, Any], work_dir: Path, science_image: str, science_reformatted: str,
                reference: str, reference_resampled: str, coverage_resampled: str) -> dict[str, Any] | None:
    """Put the science frame's render where the resampled reference is (:mod:`rapidpipe.science.difference.rendered`).

    Parameters
    ----------
    settings : dict
        The job's ``[difference]`` table; an empty ``rendered_reference_root`` does nothing.
    work_dir : Path
        The job's working directory; every name below is in it.
    science_image, science_reformatted : str
        The L2 science image, whose stem names the render, and its reformatted copy, whose header
        has the science zero point.
    reference : str
        The reference mosaic, whose zero point gain matching uses.
    reference_resampled, coverage_resampled : str
        The resampled reference and its coverage map, rewritten in place.

    Returns
    -------
    dict or None
        The render's URL, unit factor and covered fraction for the manifest; None with no root.
        A missing or misshapen render ends the job, exit 65: there is no fallback to the coadd.
    """
    root = settings.get("rendered_reference_root", "")
    if not root:
        return None
    url = root.rstrip("/") + "/" + rendered.file_name(science_image)
    try:
        render = get(url)
        if not render.is_file():            # a file:// URL is not looked at by get
            raise FileNotFoundError(url)
    except FileNotFoundError:
        raise _rejected(f"rendered reference missing: {url}") from None
    zero_point, _ = _resolve_zero_point(settings, work_dir / reference)
    science_header = fits.getheader(work_dir / science_reformatted, 0)
    try:
        record = rendered.hand_on(
            render, work_dir / reference_resampled, work_dir / coverage_resampled,
            zero_point_science=float(science_header[settings["gainmatch"]["zero_point_sci_keyword"]]),
            zero_point_reference=zero_point)
    except ValueError as exc:
        raise _rejected(f"rendered reference {url} is the wrong shape: {exc}") from None
    return {"url": url, **record}


def psf_kinds(settings: dict[str, Any]) -> list[str]:
    """The ``psfs`` kinds a difference job names as inputs under its run's ``[difference]`` table.

    The science PSF always; the reference set's row under ``"precomputed"``, and under
    ``"measured"`` when a set is named, since the fallback is bound before the job knows it needs it.

    Parameters
    ----------
    settings : dict
        The run's ``[difference]`` table.

    Returns
    -------
    list of str
        ``["science"]`` or ``["reference", "science"]``.
    """
    mode, psf_set = settings["reference_psf"], settings.get("reference_psf_set", "")
    if mode == "precomputed" or (mode == "measured" and psf_set):
        return ["reference", "science"]
    return ["science"]


def _seed(settings: dict[str, Any]) -> int | None:
    seed = int(settings["statistics"]["clip_correction_seed"])
    return seed if seed >= 0 else None


def _zero_point_override(settings: dict[str, Any]) -> float | None:
    """``[awaicgen] zprefimg``: empty (the default) means no override, so
    the reference zero point comes from the reference image's own MAGZP
    header keyword; otherwise the number to use instead,
    unconditionally."""
    value = settings["awaicgen"]["zprefimg"]
    if value == "":
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"[difference.awaicgen] zprefimg must be empty or a number, got {value!r}")
    return float(value)


def _resolve_zero_point(settings: dict[str, Any], reference_image: Path) -> tuple[float, str]:
    """The reference zero point gain matching uses, and where it came from.

    An explicit ``[awaicgen] zprefimg`` override always wins. Otherwise the
    reference image's ``MAGZP`` (the file as named, not the resampled copy,
    whose header is the science image's): the value the reference was
    built on. Missing or not a finite number fails.
    """
    override = _zero_point_override(settings)
    if override is not None:
        logger.info("zero point source=override; value=%s", override)
        return override, "override"
    header = fits.getheader(reference_image, 0)
    if "MAGZP" not in header:
        raise ValueError("reference image header has no MAGZP keyword and [awaicgen] zprefimg "
                         "is not set")
    try:
        value = float(header["MAGZP"])
    except (TypeError, ValueError) as exc:
        raise ValueError(f"reference image header MAGZP is not a number: {exc}") from exc
    if not math.isfinite(value):
        raise ValueError(f"reference image header MAGZP is not finite ({value!r})")
    logger.info("zero point source=header; value=%s", value)
    return value, "header"


# ----------------------------------------------------------------------
# Inputs
# ----------------------------------------------------------------------


@dataclass(frozen=True)
class Inputs:
    """What the job's inputs name, with local copies of their files."""

    rid: int
    exptime: float
    mjdobs: float
    infobits_science: int
    rfid: int
    infobits_reference: int
    science_image: Path
    reference_image: Path
    reference_coverage: Path
    reference_uncertainty: Path
    reference_catalog: Path
    science_psf: Path
    pid: int
    #: The bound reference ``psfs`` row (``psfid``, ``filename``, ``checksum``, ``psf_set``), fetched only if used.
    reference_psf: dict | None = None
    #: The oversampled stamp beside the science PSF, under ``[psf] fit_model = "oversampled"``.
    fit_psf: Path | None = None


def _beside(url: str, name: str) -> Path:
    """The file ``name`` in the same directory as the file ``url``, fetched like it."""
    return get(url.rsplit("/", 1)[0] + "/" + name)


def _rejected(reason: str) -> CommandExit:
    """A declared input the job cannot use: exit 65, input rejected, the reason on its row."""
    return CommandExit(int(ExitCode.INPUT_REJECTED), reason)


def read_inputs(job: JobContext) -> Inputs:
    """Read the named rows in one short transaction, fetch their files and draw a ``pid``."""
    key = {"dataset": job.dataset, "expid": int(job.scope["expid"]),
           "sca": int(job.scope["sca"]), "fid": int(job.scope["fid"])}
    named = [i for i in job.inputs if i["kind"] == "input"]
    by_product: dict[str, list[dict]] = {}
    for item in named:
        by_product.setdefault(item["product"], []).append(item)
    others = sorted(set(by_product) - {"l2files", "refimages", "psfs"})
    if others:
        raise _rejected(f"job {job.job}: difference reads l2files, refimages and psfs, not {others}")
    counts = {p: len(by_product.get(p, [])) for p in ("l2files", "refimages")}
    named_kinds = sorted((i["key"].get("kind") for i in by_product.get("psfs", [])), key=str)
    wanted = psf_kinds(job.settings["difference"])
    if counts != {"l2files": 1, "refimages": 1} or named_kinds != wanted:
        raise _rejected(f"job {job.job}: difference names one l2files, one refimages and one "
                        f"psfs input of each key kind {wanted}, got {counts} and psfs "
                        f"kinds {named_kinds}")
    psf_set = job.settings["difference"].get("reference_psf_set", "")
    (l2_in,), (ref_in,) = by_product["l2files"], by_product["refimages"]
    if l2_in["key"] != key:
        raise _rejected(f"job {job.job}: l2files input {l2_in['key']} is not the epoch {key}")
    if int(ref_in["key"]["fid"]) != key["fid"]:
        raise _rejected(f"job {job.job}: refimages input {ref_in['key']} is not the scope's fid")

    with job.connect() as conn, conn.cursor() as cur:
        cur.execute("SELECT rid, filename, exptime, mjdobs, infobits FROM l2files WHERE job = %s"
                    " AND dataset = %s AND expid = %s AND sca = %s AND fid = %s",
                    (l2_in["source_job"], key["dataset"], key["expid"], key["sca"], key["fid"]))
        l2 = cur.fetchone()
        if l2 is None:
            raise _rejected(f"job {job.job}: no l2files row {key} in job {l2_in['source_job']}")
        ref_key = ref_in["key"]
        cur.execute("SELECT rfid, filename, infobits FROM refimages WHERE job = %s"
                    " AND dataset = %s AND field = %s AND fid = %s",
                    (ref_in["source_job"], ref_key["dataset"], ref_key["field"], ref_key["fid"]))
        ref = cur.fetchone()
        if ref is None:
            raise _rejected(f"job {job.job}: no refimages row {ref_key} in job "
                            f"{ref_in['source_job']}")
        cur.execute("SELECT filename FROM refimcatalogs WHERE job = %s AND rfid = %s"
                    " AND cattype = %s ORDER BY rfcatid DESC LIMIT 1",
                    (ref_in["source_job"], ref[0], REFERENCE_CATALOG_TYPE))
        refcat = cur.fetchone()
        if refcat is None:
            raise _rejected(f"job {job.job}: reference rfid {ref[0]} has no mosaic catalog "
                            f"(refimcatalogs cattype {REFERENCE_CATALOG_TYPE})")
        psf_urls, reference_psf = {}, None
        for item in by_product["psfs"]:
            psf_key = item["key"]
            if (int(psf_key["fid"]), int(psf_key["sca"])) != (key["fid"], key["sca"]):
                raise _rejected(f"job {job.job}: psfs input {psf_key} is not the scope's fid "
                                f"and sca")
            if psf_key["kind"] == "reference":
                if psf_key.get("psf_set") != psf_set:
                    raise _rejected(f"job {job.job}: psfs input {psf_key} is not the run's "
                                    f"reference_psf_set {psf_set!r}")
                cur.execute("SELECT psfid, filename, checksum FROM psfs WHERE job = %s AND dataset = %s"
                            " AND psf_set = %s AND fid = %s AND sca = %s AND kind = 'reference'",
                            (item["source_job"], psf_key["dataset"], psf_set, psf_key["fid"],
                             psf_key["sca"]))
                row = cur.fetchone()
                if row is None:
                    raise _rejected(f"job {job.job}: no psfs row {psf_key} in job "
                                    f"{item['source_job']}")
                reference_psf = {"psfid": int(row[0]), "filename": row[1], "checksum": row[2],
                                 "psf_set": psf_set}
                continue
            cur.execute("SELECT filename FROM psfs WHERE job = %s AND dataset = %s AND fid = %s"
                        " AND sca = %s AND kind = %s",
                        (item["source_job"], psf_key["dataset"], psf_key["fid"], psf_key["sca"],
                         psf_key["kind"]))
            row = cur.fetchone()
            if row is None:
                raise _rejected(f"job {job.job}: no psfs row {psf_key} in job "
                                f"{item['source_job']}")
            psf_urls[psf_key["kind"]] = row[0]
        cur.execute("SELECT nextval(pg_get_serial_sequence('diffimages', 'pid'))")
        pid = int(cur.fetchone()[0])
        conn.commit()

    ref_url = ref[1]
    image_name = ref_url.rsplit("/", 1)[-1]
    if not image_name.endswith("_image.fits"):
        raise _rejected(f"job {job.job}: reference mosaic {image_name} is not awaicgen's "
                        f"*_image.fits")
    return Inputs(
        rid=int(l2[0]), exptime=float(l2[2]), mjdobs=float(l2[3]), infobits_science=int(l2[4] or 0),
        rfid=int(ref[0]), infobits_reference=int(ref[2] or 0),
        science_image=get(l2[1]), reference_image=get(ref_url),
        reference_coverage=_beside(ref_url, image_name.replace("_image.fits", "_cov_map.fits")),
        reference_uncertainty=_beside(ref_url,
                                      image_name.replace("_image.fits", "_uncert_image.fits")),
        reference_catalog=get(refcat[0]),
        science_psf=get(psf_urls["science"]), pid=pid, reference_psf=reference_psf,
        fit_psf=_fit_psf(job, psf_urls["science"]))


def _fit_psf(job: JobContext, science_psf_url: str) -> Path | None:
    """The oversampled stamp beside the science PSF under ``[psf] fit_model = "oversampled"``,
    else None; a missing one rejects the job (exit 65), never a fit with the science PSF."""
    if psfmodel.fit_model(job.settings) != "oversampled":
        return None
    name = psfmodel.companion_name(science_psf_url)
    try:
        return _beside(science_psf_url, name)
    except FileNotFoundError:
        raise _rejected(f"job {job.job}: [psf] fit_model = \"oversampled\" but no {name} beside "
                        f"the science PSF {science_psf_url}") from None


def _stage_input(source: Path, work_dir: Path, taken: set[str]) -> str:
    """Copy one input file into the work directory by base name; return the name."""
    name = source.name
    if name in taken:
        raise ValueError(f"two input files share the name {name!r}")
    taken.add(name)
    shutil.copyfile(source, work_dir / name)
    return name


def _unzip_science_image(work_dir: Path, name: str) -> str:
    """Gunzip a ``.fits.gz`` science image unless the ``.fits`` already exists; the ``.fits`` name."""
    if not name.endswith(".fits.gz"):
        return name
    unzipped = name.replace(".fits.gz", ".fits")
    if not (work_dir / unzipped).exists():
        with gzip.open(work_dir / name, "rb") as src, (work_dir / unzipped).open("wb") as dst:
            shutil.copyfileobj(src, dst)
        (work_dir / name).unlink()
    return unzipped


# ----------------------------------------------------------------------
# Catalog blocks
# ----------------------------------------------------------------------


@dataclass
class _Catalogs:
    """One differencer's catalog outcome: counts, files, and the mask bits it set."""

    sextractor: dict[str, int | None] = field(default_factory=dict)   # None: no catalog made
    photutils: dict[str, int | None] = field(default_factory=dict)
    parquet: dict[str, str | None] = field(default_factory=dict)
    bits: int = 0
    pixel_columns_s: float | None = None
    rb: dict[str, Any] | None = None
    rb_negative: dict[str, Any] | None = None
    xsources: dict[str, Any] | None = None
    files: list[str] = field(default_factory=list)   # this differencer's files the trim keeps


def with_catalog_zero_point(settings: dict[str, Any], science_image: Path) -> dict[str, Any]:
    """The job's table with ``[sextractor_sciimage]`` and ``[sextractor_diffimage]`` magnitudes on the science header's ``[gainmatch] zero_point_sci_keyword``.

    ``[sextractor_gainmatch]`` is left alone, because gain matching adds the zero point itself.

    Parameters
    ----------
    settings : dict
        The job's ``[difference]`` table; not changed.
    science_image : Path
        The reformatted science image (DN/s), its zero point in HDU 0.

    Returns
    -------
    dict
        A shallow copy with new ``sextractor_sciimage`` and ``sextractor_diffimage`` tables, or
        ``settings`` itself, with a warning, when the header has no zero point.
    """
    keyword = settings["gainmatch"]["zero_point_sci_keyword"]
    zero_point = fits.getheader(science_image, 0).get(keyword)
    if zero_point is None:
        logger.warning("no %s in the science-image header; science- and difference-image "
                       "SExtractor magnitudes left on MAG_ZEROPOINT = %s", keyword,
                       settings["sextractor_sciimage"]["sextractor_mag_zeropoint"])
        return settings
    logger.info("science- and difference-image SExtractor MAG_ZEROPOINT = %s", zero_point)
    return {**settings, **{table: {**settings[table], "sextractor_mag_zeropoint": str(zero_point)}
                           for table in ("sextractor_sciimage", "sextractor_diffimage")}}


def _sextractor_catalogs(*, kit: Toolkit, work_dir: Path, settings: dict[str, Any],
                         positive: dict[str, str], negative: dict[str, str], weight_image: str,
                         override_weight_type_and_filter: bool,
                         overrides: dict[str, str] | None,
                         flag_image: str | None = None) -> dict[str, int | None]:
    """The SExtractor catalogs, positive then negative; the source count per sign.

    ``flag_image``, the job's DQ flag image, is both signs' ``FLAG_IMAGE``
    (rapid_docs decision difference-dq-flags).

    A sign whose SExtractor exits nonzero or writes no catalog counts None, with a
    warning, and the job goes on: its ``infobitssci`` catalog-outcome bit is set
    (rapid_docs decision-infobitssci-gate).
    """
    paths = settings["paths"]
    counts: dict[str, int | None] = {}
    for sign, names in (("positive", positive), ("negative", negative)):
        try:
            counts[sign] = sextractor.difference_image_catalog(
                kit.runner, work_dir, settings["sextractor_diffimage"], paths["cfg_path"],
                detection_image=names["detection"], input_image=names["input"],
                weight_image=weight_image, catalog_name=names["catalog"],
                override_weight_type_and_filter=override_weight_type_and_filter,
                overrides=overrides, executable=paths["sextractor"], flag_image=flag_image)
        except (ToolFailed, FileNotFoundError) as exc:
            logger.warning("no SExtractor catalog %s on %s: %s", names["catalog"], names["input"], exc)
            counts[sign] = None
    return counts


def _outcome_bits(differencer: str, counts: dict[str, int | None]) -> int:
    """The catalog-outcome bits of ``differencer``'s signs whose SExtractor catalog was not made."""
    return sum(catalog_outcome_bit(differencer, sign) for sign, count in counts.items() if count is None)


def _run_catalogs(*, differencer: str, kit: Toolkit, work_dir: Path, settings: dict[str, Any],
                  positive: dict[str, str], negative: dict[str, str], weight_image: str,
                  psf_image: str, sky_coords_image: str, psfcat_names: dict[str, str],
                  override_weight_type_and_filter: bool, write_parquet: bool,
                  overrides: dict[str, str] | None, seed: int | None,
                  flag_image: str | None = None) -> _Catalogs:
    """The SExtractor then the Photutils catalogs, positive then negative; ``bits`` the SExtractor outcomes.

    ``positive``/``negative`` map ``detection``, ``input`` and ``catalog``
    to file names. ``psfcat_names`` holds the configured positive
    Photutils names; the negative ones add ``_negative`` to the stem.
    """
    result = _Catalogs(sextractor=_sextractor_catalogs(
        kit=kit, work_dir=work_dir, settings=settings, positive=positive, negative=negative,
        weight_image=weight_image, override_weight_type_and_filter=override_weight_type_and_filter,
        overrides=overrides, flag_image=flag_image))
    result.bits = _outcome_bits(differencer, result.sextractor)
    result.files += [names["catalog"] for sign, names in (("positive", positive), ("negative", negative))
                     if result.sextractor[sign] is not None]

    psfcat_settings = psfcat.PsfCatalogSettings.from_table(settings["psfcat_diffimage"])
    for sign, names in (("positive", positive), ("negative", negative)):
        catalog = psfcat_names["catalog"]
        finder = psfcat_names["finder"]
        residual = psfcat_names["residual"]
        if sign == "negative":
            catalog = catalog.replace(".txt", "_negative.txt")
            finder = finder.replace(".txt", "_negative.txt")
            residual = residual.replace(".fits", "_negative.fits")
        parquet = catalog.replace(".txt", ".parquet") if write_parquet else None
        outcome = kit.psf_catalog(
            psfcat_settings, image=str(work_dir / names["input"]),
            uncertainty=str(work_dir / weight_image), psf=str(work_dir / psf_image),
            sky_coords_image=str(work_dir / sky_coords_image), catalog=str(work_dir / catalog),
            finder=str(work_dir / finder), residual=str(work_dir / residual),
            parquet=str(work_dir / parquet) if parquet else None,
            label=f"{sign} {differencer} difference image", seed=seed)
        if outcome.produced:
            result.files += [catalog, finder, residual]
        result.photutils[sign] = outcome.nsources
        result.parquet[sign] = parquet if outcome.produced else None
    return result


# ----------------------------------------------------------------------
# The body
# ----------------------------------------------------------------------


def run(job: JobContext) -> None:
    settings = job.settings["difference"]
    check_settings(settings)
    psfmodel.check(job.settings)
    with step("read_inputs"):
        inputs = read_inputs(job)
    kit = toolkit()
    seed = _seed(settings)
    # The real/bogus model is SFFT-trained; SFFT's catalog is the published one. Its classifier
    # is loaded once and scores every catalog of the job.
    with step("rb_model_load"):
        rb_model = kit.rb_model(settings["rubrat"])
        rb_classifier = None if rb_model is None else kit.rb_classifier(rb_model, settings["rubrat"])
        named_scorers = kit.scorers(settings)

    paths = settings["paths"]
    cfg_path = paths["cfg_path"]
    python_cmd = paths["python"] or sys.executable
    sca_gain = float(settings["instrument"]["sca_gain"])
    sca_readout_noise = float(settings["instrument"]["sca_readout_noise"])
    saturation_level_sciimage = float(settings["sci_image"]["saturation_level"])
    saturation_level_refimage = float(settings["ref_image"]["saturation_level"])
    zogy_settings = settings["zogy"]
    thresh = float(zogy_settings["post_zogy_keep_diffimg_lower_cov_map_thresh"])

    work_dir = job.path / paths["work_subdirectory"]
    work_dir.mkdir(parents=True, exist_ok=True)
    taken: set[str] = set()
    with step("stage_inputs"):
        staged = {name: _stage_input(path, work_dir, taken) for name, path in (
            ("science", inputs.science_image), ("reference", inputs.reference_image),
            ("coverage", inputs.reference_coverage), ("uncertainty", inputs.reference_uncertainty),
            ("catalog", inputs.reference_catalog), ("science_psf", inputs.science_psf))
            + ((("fit_psf", inputs.fit_psf),) if inputs.fit_psf is not None else ())}
        science_image_filename = _unzip_science_image(work_dir, staged["science"])

    def w(name: str) -> Path:
        return work_dir / name

    # Intake's effective gain [e-/DN] and readout noise [e-] from the L2 err, when it derived them;
    # else the run's [instrument] values. No GAIN or RDNOISE stays in the science image.
    sci_noise = science_noise(w(science_image_filename), sca_gain, sca_readout_noise)
    logger.info("science noise: gain %s e-/DN, readout noise %s e- (%s); err image %s",
                sci_noise.gain, sci_noise.readout_noise, sci_noise.source, sci_noise.use_err)

    # Image statistics for resizing (HDU 1 of the L2 file).
    with step("reformat"):
        stats_sci_img = statistics.fits_data_statistics_with_clipping(
            w(science_image_filename), 3.0, 1, saturation_level_sciimage, seed=seed)
        avg_sci_img = stats_sci_img["clippedavg"]
        # infobitssci bits 6 to 8: the same statistics, on its finite pixels, in DN/s as reformat scales them.
        science = science_image_numbers(stats_sci_img, fits.getheader(w(science_image_filename), 1)["EXPTIME"])

        # Reformat and simple-model uncertainty.
        reformatted_science_image_filename = science_image_filename.replace(".fits", "_reformatted.fits")
        reformatted_science_uncert_image_filename = science_image_filename.replace(
            ".fits", "_reformatted_unc.fits")
        reformat.reformat_simdata_fits_file_and_compute_uncertainty_image_via_simple_model(
            w(science_image_filename), sca_gain, sca_readout_noise, avg_sci_img,
            w(reformatted_science_image_filename), w(reformatted_science_uncert_image_filename))
        if sci_noise.use_err:
            # The L2 err replaces the simple model wherever the science uncertainty is read.
            reformat.reformat_err_image_as_uncertainty_image(
                w(science_image_filename), w(reformatted_science_uncert_image_filename))
        # The L2 DQ as every difference-image SExtractor run's flag image, on the
        # padded grid; all zero without DQ (rapid_docs decision difference-dq-flags).
        dq_flag_image_filename = science_image_filename.replace(".fits", "_dqflags.fits")
        if not reformat.write_dq_flag_image(w(science_image_filename), w(dq_flag_image_filename)):
            logger.info("science image has no DQ: the SExtractor flag image is all zero")

    settings = with_catalog_zero_point(settings, w(reformatted_science_image_filename))

    # Science-image catalog and point-source FWHM; reference FWHM from its catalog.
    filename_sciimage_catalog = reformatted_science_image_filename.replace(".fits", "_secat.txt")
    with step("science_catalog"):
        sextractor.generate_science_image_catalog(
            kit.runner, work_dir, reformatted_science_image_filename,
            reformatted_science_uncert_image_filename, cfg_path, settings["sextractor_sciimage"],
            filename_sciimage_catalog, executable=paths["sextractor"])
        fwhm_sci, _ = sextractor.fwhm_from_catalog(
            w(filename_sciimage_catalog), cfg_path + "/rapidSexParamsSciImage.inp", "sci")
        fwhm_ref, _ = sextractor.fwhm_from_catalog(
            w(staged["catalog"]), cfg_path + "/rapidSexParamsRefImage.inp", "ref")
    science["sciimage_fwhm"] = float(fwhm_sci)

    # SWarp the reference bundle into the science image's distortion frame.
    # The reference (an awaicgen coadd) has no distortion: no PV conversion.
    with step("resample"):
        (sci_fits_file_with_pv, _ref_pv, _ref_cov_pv, _ref_unc_pv,
         output_resampled_reference_image,
         output_resampled_reference_cov_map,
         output_resampled_reference_uncert_image) = \
            resample.resample_reference_image_to_science_image_with_pv_distortion(
                kit.runner, work_dir, reformatted_science_image_filename, 0,
                staged["reference"], staged["coverage"], staged["uncertainty"],
                0, False, settings["swarp"], executable=paths["swarp"], sip_to_pv=kit.sip_to_pv)
    for output in (output_resampled_reference_image, output_resampled_reference_cov_map,
                   output_resampled_reference_uncert_image):
        # SWarp has read the .head symlinks; they would publish as copies.
        w(output.replace(".fits", ".head")).unlink(missing_ok=True)
        # No GAIN in a reference image's header (rapidpipe.science.effective_gain).
        effective_gain.update_fits_keywords(w(output))
    # [difference] rendered_reference_root: from here on the reference is the frame's render.
    render_record = take_render(settings, work_dir, science_image_filename, reformatted_science_image_filename,
                                staged["reference"], output_resampled_reference_image,
                                output_resampled_reference_cov_map)
    if render_record and settings["sfft"].get("sfft_zero_margin", "") == "":
        # A render has no model on the frame's masked star cores, so it is 0 there and the frame is not:
        # SFFT's kernel fit leaves the uncovered pixels out, and no others.
        settings = {**settings, "sfft": {**settings["sfft"], "sfft_zero_margin": "0"}}
    covered = covered_share(w(output_resampled_reference_cov_map), settings)

    # Normalise the science PSF (the reference PSF is measured below).
    filename_sciimage_psf_normalized = staged["science_psf"].replace(".fits", "_normalized.fits")
    psf.normalize_image(w(staged["science_psf"]), 0, w(filename_sciimage_psf_normalized))
    try:                    # infobitssci bit 10
        science["sciimage_maglim"] = limmag.limiting_magnitude(
            w(reformatted_science_image_filename), w(filename_sciimage_psf_normalized))
    except Exception as exc:  # noqa: BLE001 - a number not computed sets no bit
        logger.warning("science image: no limiting magnitude (%s)", exc)

    # Background-subtract the science image and, with [bkgest]
    # subtract_from_reference, the resampled reference with the same bkgest.
    bkgest = settings["bkgest"]
    swarp_subtracts = settings["swarp"]["swarp_subtract_back"].strip().upper() != "N"
    with step("background"):
        filename_bkg_subbed_science_image = background.subtract_background(
            kit.runner, work_dir, paths["bkgest_code"], paths["bkgest_include_dir"],
            sci_fits_file_with_pv, bkgest)
    sci_noise.write(w(filename_bkg_subbed_science_image))
    if not bkgest["subtract_from_reference"] and not swarp_subtracts:
        logger.warning("neither SWarp nor bkgest subtracts the reference-image background")
    if bkgest["subtract_from_reference"]:
        if swarp_subtracts:
            logger.warning("SWarp SUBTRACT_BACK is on, so bkgest only removes what SWarp left behind")
        with step("background"):
            background.subtract_reference_background(
                kit.runner, work_dir, paths["bkgest_code"], paths["bkgest_include_dir"],
                output_resampled_reference_image, output_resampled_reference_cov_map, bkgest)

    # The reference PSF: measured on the resampled, background-subtracted reference, or the bound set's.
    with step("refpsf"):
        refpsf_record, metrics, measured_psf, measurement = _measure_reference_psf(
            kit, w(output_resampled_reference_image), w(output_resampled_reference_cov_map), thresh,
            w(filename_sciimage_psf_normalized), w(REFERENCE_PSF_NAME), settings["reference_psf"],
            inputs.reference_psf)
    metrics["refpsf_s"] = refpsf_record["seconds"]
    metrics.update(covered)
    metrics.update({k: v for k, v in science.items() if v is not None})
    # The reference catalog's sky positions; the metrics' stars, the measurement's finder stars
    # or, when nothing was measured, the catalog's own (_catalog_stars).
    with step("registration"):
        reference_sky = sextractor.parse_ascii_text_sextractor_catalog(
            w(staged["catalog"]), cfg_path + "/rapidSexParamsRefImage.inp", REFERENCE_CATALOG_COLUMNS)
        science_pixels = fits.getdata(w(filename_bkg_subbed_science_image), 0).astype(float)
        reference_pixels = fits.getdata(w(output_resampled_reference_image), 0).astype(float)
        # Read here, before the science image's masked pixels become 0.0 for the differencers.
        holes = quality.core_holes(science_pixels, fits.getdata(w(output_resampled_reference_cov_map), 0))
        found, stars_xy = measured_psf.found, measured_psf.stars_xy
        if refpsf_record["mode"] != "measured" or refpsf_record.get("fallback"):
            found, stars_xy = _catalog_stars(
                reference_sky, fits.getheader(w(filename_bkg_subbed_science_image), 0), reference_pixels,
                science_pixels, holes)
        # Registration, before the subpixel offset corrects it; the science stars' own width beside
        # the ePSF's.
        metrics.update(quality.registration(science_pixels, reference_pixels, stars_xy))
        sci_star_sigma = quality.star_sigma(science_pixels, stars_xy)
        if sci_star_sigma is not None:
            metrics["sci_star_sigma_px"] = sci_star_sigma
            if metrics["sci_psf_sigma_px"] > 0:
                metrics["sci_star_psf_sigma_ratio"] = sci_star_sigma / metrics["sci_psf_sigma_px"]
        # The science image's stars at the measurement's own, for the added variance (bits 19, 20).
        if measurement is not None:
            at_refpsf_stars = (sci_star_sigma if stars_xy is measurement.stars_xy
                               else quality.star_sigma(science_pixels, measurement.stars_xy))
            refpsf_record["measurement"].update(added_variance(refpsf_record["measurement"], at_refpsf_stars))
            if "refpsf_stars" in metrics and refpsf_record["measurement"]["ref_sci_added_variance_px2"] is not None:
                metrics["ref_sci_added_variance_px2"] = refpsf_record["measurement"]["ref_sci_added_variance_px2"]
        del science_pixels, reference_pixels

    # Gain matching, with the reference zero point the reference was built on.
    zero_point, zero_point_source = _resolve_zero_point(settings, w(staged["reference"]))
    filename_scigainmatchsexcat_catalog = filename_bkg_subbed_science_image.replace(
        ".fits", "_scigainmatchsexcat.txt")
    filename_refgainmatchsexcat_catalog = output_resampled_reference_image.replace(
        ".fits", "_refgainmatchsexcat.txt")
    with step("gainmatch"):
        scalefac, dxrmsfin_measured, dyrmsfin_measured, dxmedianfin, dymedianfin = \
            gainmatch.gain_match_science_and_reference_images(
                kit.runner, work_dir,
                filename_bkg_subbed_science_image, reformatted_science_uncert_image_filename,
                filename_scigainmatchsexcat_catalog,
                output_resampled_reference_image, output_resampled_reference_uncert_image,
                filename_refgainmatchsexcat_catalog,
                zero_point, settings["gainmatch"],
                settings["sextractor_gainmatch"], fwhm_sci, fwhm_ref,
                float(zogy_settings["astrometric_uncert_x"]),
                float(zogy_settings["astrometric_uncert_y"]),
                cfg_path, executable=paths["sextractor"])
    logger.info("scalefac,dxrmsfin,dyrmsfin,dxmedianfin,dymedianfin = %s %s %s %s %s",
                scalefac, dxrmsfin_measured, dyrmsfin_measured, dxmedianfin, dymedianfin)
    scalefacref = 1. / scalefac
    metrics["scalefacref"] = float(scalefacref)

    with step("sfft_inputs"):
        output_resampled_gainmatched_reference_image = output_resampled_reference_image.replace(
            ".fits", "_gainmatched.fits")
        scale_image_data(w(output_resampled_reference_image), scalefacref,
                         w(output_resampled_gainmatched_reference_image))
        output_resampled_gainmatched_reference_uncert_image = \
            output_resampled_reference_uncert_image.replace(".fits", "_gainmatched.fits")
        scale_image_data(w(output_resampled_reference_uncert_image), scalefacref,
                         w(output_resampled_gainmatched_reference_uncert_image))

        # NaNs in the differencers' input images become 0.0 (the science image's until it is published);
        # extreme artifacts are repaired.
        nan_indices_sciimage = repair.replace_nans_with_value(w(filename_bkg_subbed_science_image), 0.0)
        if settings["sci_image"]["repair_extreme_artifact_pixels"]:
            n_artifacts_repaired = repair.repair_extreme_artifact_pixels(
                w(filename_bkg_subbed_science_image),
                float(settings["sci_image"]["extreme_artifact_threshold"]))
            logger.info("Number of extreme artifact pixels repaired in science image = %s",
                        n_artifacts_repaired)
        nan_indices_refimage = repair.replace_nans_with_value(
            w(output_resampled_gainmatched_reference_image), 0.0)

        # Statistics for ZOGY, of the reformatted science image and the
        # resampled reference before gain matching.
        stats_sci_img = statistics.fits_data_statistics_with_clipping(
            w(reformatted_science_image_filename), 3.0, 0, saturation_level_sciimage, seed=seed)
        std_sci_img = stats_sci_img["clippedstd"]
        stats_ref_img = statistics.fits_data_statistics_with_clipping(
            w(output_resampled_reference_image), 3.0, 0, saturation_level_refimage, seed=seed)
        std_ref_img = stats_ref_img["clippedstd"]

        repair.replace_nans_with_value(w(reformatted_science_uncert_image_filename), std_sci_img)
        repair.replace_nans_with_value(w(output_resampled_gainmatched_reference_uncert_image), std_ref_img)

        # Subpixel offset of the reference by the measured medians.
        offsets.apply_subpixel_orthogonal_offsets(
            w(output_resampled_gainmatched_reference_image), dxmedianfin, dymedianfin)

    if "rimtimsim" in science_image_filename:
        psf.transpose_image_data(w(filename_sciimage_psf_normalized))

    # Every difference uncertainty's science term: the reformatted L2 err's source variance, when used.
    science_err = w(reformatted_science_uncert_image_filename) if sci_noise.use_err else None

    # ZOGY is given a fixed astrometric uncertainty (0.0 as shipped), not the
    # measured RMS, which the manifest records.
    zogy_astrometric_sigma = float(zogy_settings["astrometric_sigma"])
    # [difference.zogy] run_zogy = false skips all of it:
    # no ZOGY image or catalog, so its two outcome bits are never set.
    run_zogy = bool(zogy_settings["run_zogy"])
    zogy_catalogs = _Catalogs()
    if run_zogy:
        filename_diffimage = zogy_settings["zogy_output_diffimage_file"]
        filename_diffpsf = zogy_settings["zogy_output_diffpsf_file"]
        filename_scorrimage = zogy_settings["zogy_output_scorrimage_file"]
        zogy_sn, zogy_sr = zogy.zogy_background_sigmas(
            zogy_settings["zogy_sn_sr_from_uncertainty_maps"],
            w(reformatted_science_uncert_image_filename),
            w(output_resampled_gainmatched_reference_uncert_image),
            std_sci_img, std_ref_img, scalefacref)
        logger.info("zogy_sn,zogy_sr = %s %s", zogy_sn, zogy_sr)
        with step("zogy"):
            kit.runner.run(zogy.build_zogy_command(
                python_cmd, paths["zogy_code"],
                filename_bkg_subbed_science_image, output_resampled_gainmatched_reference_image,
                filename_sciimage_psf_normalized, REFERENCE_PSF_NAME,
                reformatted_science_uncert_image_filename,
                output_resampled_gainmatched_reference_uncert_image,
                zogy_sn, zogy_sr, zogy_astrometric_sigma, zogy_astrometric_sigma,
                filename_diffimage, filename_diffpsf, filename_scorrimage), cwd=work_dir)

        # Mask with the resampled coverage map, restore NaNs, negate.
        filename_diffimage_masked = filename_diffimage.replace(".fits", "_masked.fits")
        filename_scorrimage_masked = filename_scorrimage.replace(".fits", "_masked.fits")
        for source, target in ((filename_diffimage, filename_diffimage_masked),
                               (filename_scorrimage, filename_scorrimage_masked)):
            masking.mask_difference_image_with_resampled_reference_cov_map(
                w(source), w(output_resampled_reference_cov_map), w(target), thresh)
        for target in (filename_diffimage_masked, filename_scorrimage_masked):
            _restore_nans(w(target), nan_indices_sciimage, nan_indices_refimage)
        filename_diffimage_masked_negative = filename_diffimage_masked.replace(".fits", "_negative.fits")
        scale_image_data(w(filename_diffimage_masked), -1.0, w(filename_diffimage_masked_negative))
        filename_scorrimage_masked_negative = filename_scorrimage_masked.replace(".fits", "_negative.fits")
        scale_image_data(w(filename_scorrimage_masked), -1.0, w(filename_scorrimage_masked_negative))

        # Difference uncertainty: the catalogs' weight and error image.
        filename_diffimage_unc_masked = filename_diffimage_masked.replace("masked.fits", "uncert_masked.fits")
        uncertainty.compute_diffimage_uncertainty(
            sci_noise.gain_times_exptime,
            w(filename_bkg_subbed_science_image),
            w(output_resampled_gainmatched_reference_image),
            w(output_resampled_reference_cov_map), thresh,
            w(filename_diffimage_masked), w(filename_diffimage_unc_masked), seed=seed,
            science_err_filename=science_err)

        # ZOGY's catalogs detect on S_corr.
        psfcat_table = settings["psfcat_diffimage"]
        with step("zogy_catalogs"):
            zogy_catalogs = _run_catalogs(
                differencer="zogy", kit=kit, work_dir=work_dir, settings=settings,
                positive={"detection": filename_scorrimage_masked, "input": filename_diffimage_masked,
                          "catalog": filename_diffimage_masked.replace(".fits", ".txt")},
                negative={"detection": filename_scorrimage_masked_negative,
                          "input": filename_diffimage_masked_negative,
                          "catalog": filename_diffimage_masked_negative.replace(".fits", ".txt")},
                weight_image=filename_diffimage_unc_masked, psf_image=filename_diffpsf,
                sky_coords_image=reformatted_science_image_filename,
                psfcat_names={"catalog": psfcat_table["output_zogy_psfcat_filename"],
                              "finder": psfcat_table["output_zogy_psfcat_finder_filename"],
                              "residual": psfcat_table["output_zogy_psfcat_residual_filename"]},
                override_weight_type_and_filter=True, write_parquet=True, overrides=None, seed=seed,
                flag_image=dq_flag_image_filename)
        zogy_catalogs.files += [filename_diffimage_masked, filename_diffimage_masked_negative,
                                filename_diffimage_unc_masked, filename_diffpsf,
                                filename_scorrimage_masked, filename_scorrimage_masked_negative]
    infobits = zogy_catalogs.bits

    common = dict(kit=kit, work_dir=work_dir, settings=settings, seed=seed, flag_image=dq_flag_image_filename,
                  filename_bkg_subbed_science_image=filename_bkg_subbed_science_image,
                  gainmatched_reference=output_resampled_gainmatched_reference_image,
                  resampled_cov_map=output_resampled_reference_cov_map,
                  nan_indices=(nan_indices_sciimage, nan_indices_refimage),
                  reformatted_science_image=reformatted_science_image_filename,
                  gain_times_exptime=sci_noise.gain_times_exptime, science_err=science_err, thresh=thresh)
    rb = None if rb_model is None else (rb_classifier, realbogus.filter_of(w(science_image_filename)))
    sfft_names, sfft_catalogs = _run_sfft(
        science_image_filename=science_image_filename,
        scigainmatch_catalog=filename_scigainmatchsexcat_catalog,
        refgainmatch_catalog=filename_refgainmatchsexcat_catalog,
        science_psf=filename_sciimage_psf_normalized, reference_psf=REFERENCE_PSF_NAME,
        rb=rb, with_xsources=True, fit_psf=staged.get("fit_psf"), **common)
    infobits |= sfft_catalogs.bits
    metrics["pixel_columns_s"] = sfft_catalogs.pixel_columns_s
    if sfft_catalogs.rb is not None:
        sfft_catalogs.rb.update(model=rb_model.prefix, version=rb_model.version)
        metrics["rb_s"] = sfft_catalogs.rb["call_seconds"]
        metrics["n_rb_scored"] = sfft_catalogs.rb["scored"]
    if sfft_catalogs.rb_negative is not None:
        sfft_catalogs.rb_negative.update(model=rb_model.prefix, version=rb_model.version)
        metrics["n_rb_scored_negative"] = sfft_catalogs.rb_negative["scored"]
        metrics["rb_s"] = metrics.get("rb_s", 0.0) + sfft_catalogs.rb_negative["call_seconds"]
    if rb is not None:
        metrics.update(rb_metrics(rb_classifier, {
            "psf_positive": sfft_catalogs.rb, "psf_negative": sfft_catalogs.rb_negative,
            **{f"xs_{sign}": summary
               for sign, summary in (sfft_catalogs.xsources or {}).get("rb", {}).items()}}))
    naive_files = []
    if settings["naive_diffimage"]["naive_diffimage_flag"]:
        with step("naive"):
            naive_files, naive_bits = _run_naive(**common)
        infobits |= naive_bits

    # Rows: SFFT's positive difference image, the only one registered, and its positive and
    # negative PSF-fit catalogs.
    published_image, published_unc, published_psf = (
        sfft_names["diffimage"], sfft_names["diffimage_unc"], sfft_names["diffpsf"])
    published_catalogs = sfft_catalogs
    with step("source_set"):
        correlation = noise.noise_correlation(fits.getdata(w(published_image), 0))
        if correlation is not None:
            metrics["noise_correlation"] = correlation
        with fits.open(w(published_image)) as hdul:
            header = hdul[0].header.copy()
        parquet = published_catalogs.parquet["positive"]
        if parquet is None:
            logger.warning("no SFFT PSF-fit catalog: the source set is empty")
        catalog = pq.read_table(w(parquet)) if parquet else _EMPTY_CATALOG
        # The negative difference image's PSF-fit catalog is loaded too, isdiffpos false.
        negative_parquet = published_catalogs.parquet["negative"]
        if negative_parquet is None:
            logger.warning("no SFFT negative PSF-fit catalog: the set has no negative sources")
        negative_catalog = pq.read_table(w(negative_parquet)) if negative_parquet else _EMPTY_CATALOG

    with step("source_set"):
        centre, corners = image_centre_and_corners(WCS(header), header["NAXIS1"], header["NAXIS2"])
        footprint = {"ra0": centre["ra"], "dec0": centre["dec"]}
        for n, (ra, dec) in enumerate(corners, start=1):
            footprint[f"ra{n}"], footprint[f"dec{n}"] = ra, dec
        key = {"dataset": job.dataset, "expid": int(job.scope["expid"]),
               "sca": int(job.scope["sca"]), "fid": int(job.scope["fid"])}
        set_options = dict(max_sources=settings.get("max_sources"), xy_fit_min=settings["xy_fit_min"],
                           xy_fit_max_offset=settings["xy_fit_max_offset"], **sources_prefilter(settings))
        sources, candidates = source_set(
            catalog, key, inputs.pid, inputs.mjdobs, header["NAXIS1"], header["NAXIS2"], **set_options)
        # A negative source's sid follows the positive catalog's ids, so the two number apart.
        offset = int(max(catalog.column("id").to_pylist(), default=0))
        negative_sources, negative_candidates = source_set(
            negative_catalog, key, inputs.pid, inputs.mjdobs, header["NAXIS1"], header["NAXIS2"],
            isdiffpos=False, sid_offset=offset, **set_options)
        reference_xy, reference_sky_rows = _reference_on_grid(reference_sky, header)
        sources, in_footprint = flag_bright_footprint(sources, reference_xy, reference_sky_rows,
                                                      zero_point)
        negative_sources, _ = flag_bright_footprint(negative_sources, reference_xy, reference_sky_rows,
                                                    zero_point)
        # [difference] skip_loading_sources_records: the set is declared with no rows, so its
        # binding still opens (xsources are official through it) and nothing is associated; the
        # quality metrics below are still the computed set's.
        skip_sources = bool(settings.get("skip_loading_sources_records", False))
        # A sign with no catalog maps from the all-float empty catalog: take the other's types.
        schema = negative_sources.schema if negative_sources.num_rows and not sources.num_rows \
            else sources.schema
        both = pa.concat_tables([sources.cast(schema), negative_sources.cast(schema)])
        loaded_sources = both.slice(0, 0) if skip_sources else both
        pq.write_table(loaded_sources, job.path / "sources.parquet")
    outputs = [("diffimages", "diffimages.parquet"), ("sources", "sources.parquet")]
    xsources_record = None
    if sfft_catalogs.xsources is not None:
        with step("xsources_set"):
            xsources_rows, xsources_record = xsources_set(sfft_catalogs.xsources, settings, key,
                                                          inputs.pid, inputs.mjdobs)
            xsource_flags = job.settings["associate"]["xsource_flags"]
            if named_scorers:
                xsources_rows, score_rows = scorers.score_rows(xsources_rows, named_scorers, xsource_flags)
                xsources_record["scorers"] = [{"name": s.name, "version": s.version} for s in named_scorers]
        pq.write_table(xsources_rows, job.path / "xsources.parquet")
        outputs.append(("xsources", "xsources.parquet", xsources.database_rows(xsources_rows, xsource_flags)))
        if named_scorers:
            pq.write_table(score_rows, job.path / "xsource_scores.parquet")
            outputs.append(("xsource_scores", "xsource_scores.parquet"))
        metrics.update(n_xsources=xsources_rows.num_rows,
                       n_xsources_read=sum(xsources_record["read"].values()),
                       n_xsources_fitted=sum(xsources_record["fitted"].values()),
                       xsources_s=xsources_record["seconds"])
        metrics.update(quality.xsource_counts(
            xsources_record["read"]["positive"], xsources_rows.column("isdiffpos").to_numpy(zero_copy_only=False),
            xsources_rows.column("snrfit").to_numpy(zero_copy_only=False)))
    # The metrics read the products before the trim gzips them, so the grade is in the image's header.
    with step("quality_metrics"):
        residual_stars = _quality_metrics(
            metrics, found, holes, thresh=thresh, candidates=candidates, sources=sources,
            catalog=catalog, in_footprint=in_footprint,
            gainmatched_reference=w(output_resampled_gainmatched_reference_image),
            difference=w(published_image),
            coverage=w(output_resampled_reference_cov_map), reference_xy=reference_xy)
    metrics.update(n_candidates_negative=int(negative_candidates),
                   n_sources_negative=negative_sources.num_rows)
    dx, dy = metrics.get("registration_dx_px"), metrics.get("registration_dy_px")
    if dx is not None and dy is not None:
        metrics["registration_px"] = math.hypot(dx, dy)
    infobits |= gate.grade({
        **science, "sfft_n_pos_sxcat_sources": published_catalogs.sextractor.get("positive"),
        "refpsf_failed": refpsf_record.get("measure_error") is not None, **refpsf_record["measurement"],
        **{name: metrics.get(name) for name in (
            "usable_fraction", "reference_covered_fraction", "registration_px", "n_xsources_read_positive",
            "n_xsources_snr_gt20", "core_fraction", "ring_fraction")}}, job.settings.get("gate"))
    metrics["infobitssci"] = infobits
    stamp_infobits(w(published_image), infobits, inputs.pid, job.job, gate.thresholds(job.settings.get("gate")),
                   Path(cfg_path) / DEFINITIONS_FILE)
    logger.info("difference: expid %s -> pid %s, %d of %d positive and %d of %d negative sources kept,"
                " infobitssci %d", key["expid"], inputs.pid, sources.num_rows, candidates,
                negative_sources.num_rows, negative_candidates, infobits)

    diagnostics = [p for c in (sfft_catalogs, zogy_catalogs) for p in c.parquet.values() if p]
    # The rest of what is kept: the intermediate products and every differencer's images and catalogs.
    dev_files = [science_image_filename, reformatted_science_image_filename,
                 reformatted_science_uncert_image_filename, sci_fits_file_with_pv,
                 output_resampled_reference_image, output_resampled_reference_uncert_image,
                 filename_sciimage_psf_normalized, filename_scigainmatchsexcat_catalog,
                 filename_refgainmatchsexcat_catalog,
                 output_resampled_gainmatched_reference_uncert_image,
                 *zogy_catalogs.files, *sfft_catalogs.files, *naive_files]
    # GAINEFF and RDNOIEFF in every difference image, and no GAIN in anything published.
    difference_images = [name for name in (
        *((filename_diffimage_masked, filename_diffimage_masked_negative) if run_zogy else ()),
        sfft_names["diffimage"], sfft_names["diffimage"].replace(".fits", "_negative.fits"),
        sfft_names["cconvdiff"], sfft_names["cconvdiff"].replace(".fits", "_negative.fits"),
        *naive_files) if name.endswith(".fits") and "uncert" not in name and w(name).exists()]
    for name in difference_images:
        sci_noise.write(w(name))
    # The science image's error meshes, from the file as it is published and the packet reads it.
    with step("trim"):
        for name in {published_image, published_unc, output_resampled_reference_cov_map, published_psf,
                     output_resampled_gainmatched_reference_image, REFERENCE_PSF_NAME,
                     *[f for f in dev_files if f.endswith(".fits")]}:
            if w(name).exists():
                effective_gain.update_fits_keywords(w(name))
        # The differencers have run: the science image is published with its masked pixels NaN again,
        # so no reader takes the 0.0 they were given for a measurement.
        _restore_nans(w(filename_bkg_subbed_science_image), nan_indices_sciimage, None)
        # The gain-matched reference likewise, by the difference images' own rule: SWarp writes 0.0, not
        # NaN, where the reference has no coverage, and a fraction of the light at a hole's edge. After
        # the quality metrics, which read the image the differencers had.
        masking.mask_difference_image_with_resampled_reference_cov_map(
            w(output_resampled_gainmatched_reference_image), w(output_resampled_reference_cov_map),
            w(output_resampled_gainmatched_reference_image), thresh)
        _restore_nans(w(output_resampled_gainmatched_reference_image), None, nan_indices_refimage)
        error_start = time.perf_counter()
        forced.write_error_meshes(w(forced.SCI_ERROR_BASENAME),
                                  forced.science_error_meshes(w(filename_bkg_subbed_science_image)))
        metrics["sci_error_meshes_s"] = round(time.perf_counter() - error_start, 3)
        images = [output_resampled_reference_cov_map, published_psf,
                  output_resampled_gainmatched_reference_image, REFERENCE_PSF_NAME,
                  *[f for f in dev_files if f.endswith(".fits")]]
        plain = [published_image, published_unc, filename_bkg_subbed_science_image, forced.SCI_ERROR_BASENAME]
        injection_mark.write([w(name) for name in dict.fromkeys(images + plain)],
                             injection_mark.read([inputs.science_image, inputs.reference_image]))
        published = trim(work_dir, images=images,
                         others=diagnostics + [f for f in dev_files if not f.endswith(".fits")], plain=plain)
    metrics["gzip_s"] = published["gzip_s"]
    filename_diffimage_published = published_image
    diffimage = {
        "pid": inputs.pid, **key, "rid": inputs.rid, "rfid": inputs.rfid,
        "field": tessellation_field(centre["ra"], centre["dec"]),
        "jd": inputs.mjdobs + 2400000.5, **footprint,
        "infobitssci": infobits, "infobitsref": inputs.infobits_reference,
        "filename": job.prefix + w(filename_diffimage_published).relative_to(job.path).as_posix(),
        "checksum": _md5_of_file(w(filename_diffimage_published)), "status": STATUS_GOOD,
    }
    pq.write_table(pa.Table.from_pylist([diffimage], schema=DIFFIMAGES_SCHEMA), job.path / "diffimages.parquet")
    pq.write_table(pa.table(diffimmeta_row(
        pid=inputs.pid, key=key, field=diffimage["field"],
        nsexcatsources=sum(n for n in published_catalogs.sextractor.values() if n is not None),
        scalefacref=scalefacref, gain_match=(dxrmsfin_measured, dyrmsfin_measured, dxmedianfin, dymedianfin),
        prefiltered=xsources_record["kept"]["positive"] if xsources_record else None, metrics=metrics,
        refpsf_measurement=refpsf_record["measurement"]),
        schema=DIFFIMMETA_SCHEMA), job.path / "diffimmeta.parquet")
    outputs.append(("diffimmeta", "diffimmeta.parquet"))
    with step("associate"):
        reads, catalog, association = associate(job, loaded_sources, diffimage["field"])
    metrics.update(n_objects_read=association["objects_read"],
                   n_objects_founded=association["founded"],
                   n_memberships=association["memberships"],
                   n_sources_out_of_field=association["sources_out_of_field"])
    outputs += [("objects", "objects.parquet"), ("memberships", "memberships.parquet")]
    xcatalog = {}
    if sfft_catalogs.xsources is not None:     # the xsources' cross-match
        with step("associate"):
            xreads, xcatalog["xcatalog"], xassociation = xassociate(job, xsources_rows)
        reads = reads + xreads
        xcatalog["xassociation"] = xassociation
        metrics.update(n_xobjects_read=xassociation["objects_read"],
                       n_xobjects_founded=xassociation["founded"],
                       n_xmemberships=xassociation["memberships"])
        outputs += [("xobjects", "xobjects.parquet"), ("xmemberships", "xmemberships.parquet")]
    with step("manifest"):
        job.write_manifest(
            outputs,
            empty_ok=("sources", "xsources"),       # a difference with nothing above the cut
            reads=reads, catalog=catalog, association=association, **xcatalog,
            difference={
                "pid": inputs.pid, "rid": inputs.rid, "rfid": inputs.rfid,
                "zero_point": {"value": zero_point, "source": zero_point_source},
                "fwhm_arcsec": {"science": fwhm_sci, "reference": fwhm_ref},
                "scalefacref": float(scalefacref),
                "registration_residual": {"x_rms": dxrmsfin_measured, "y_rms": dyrmsfin_measured,
                                          "x_median": float(dxmedianfin),
                                          "y_median": float(dymedianfin)},
                "zogy_astrometric_sigma": zogy_astrometric_sigma,
                "differencer": "sfft",
                "source_counts": {"sextractor": published_catalogs.sextractor,
                                  "photutils": published_catalogs.photutils},
                "zogy_source_counts": {"sextractor": zogy_catalogs.sextractor,
                                       "photutils": zogy_catalogs.photutils} if run_zogy else None,
                "sfft_source_counts": {"sextractor": sfft_catalogs.sextractor,
                                       "photutils": sfft_catalogs.photutils},
                "sources_before_cap": {"positive": candidates, "negative": negative_candidates},
                "sources_kept": {"positive": sources.num_rows, "negative": negative_sources.num_rows},
                "sources_loaded": not skip_sources,
                "rb": sfft_catalogs.rb, "rb_negative": sfft_catalogs.rb_negative,
                "xsources": xsources_record,
                "infobits_science_l2": inputs.infobits_science,
                "refpsf": refpsf_record, "residual_stars": residual_stars, "published": published,
                **({"rendered_reference": render_record} if render_record else {})},
            metrics=metrics)


@dataclass(frozen=True)
class ScienceNoise:
    """The science image's gain and readout noise, and whether its L2 err is the science uncertainty."""

    gain: float               # [e-/DN]
    readout_noise: float      # [e-]
    source: str               # "effective" (intake's GAINEFF and RDNOIEFF) or "settings" ([instrument])
    use_err: bool             # the reformatted L2 ERR replaces the simple-model uncertainty
    exptime: float            # [s], the science image's EXPTIME

    @property
    def gain_times_exptime(self) -> float:
        """The gain of a DN/s image [e- per DN/s]."""
        return self.gain * self.exptime

    def write(self, path: Path) -> None:
        """Write ``GAINEFF`` [e- per DN/s] and ``RDNOIEFF`` [e-] into a DN/s image's primary header, removing ``GAIN``."""
        effective_gain.update_fits_keywords(path, gain=self.gain_times_exptime, readout_noise=self.readout_noise,
                                            units="DN/s", source=self.source)


def science_noise(science_image: Path, sca_gain: float, sca_readout_noise: float) -> ScienceNoise:
    """The science image's noise parameters, its ``GAIN`` and ``RDNOISE`` cards removed from every HDU.

    Parameters
    ----------
    science_image : pathlib.Path
        The unzipped L2 FITS file, updated in place.
    sca_gain, sca_readout_noise : float
        The run's ``[instrument]`` values [e-/DN] and [e-], used when the
        primary header has no ``GAINEFF`` and ``RDNOIEFF``.

    Returns
    -------
    ScienceNoise
        Intake's effective values when the primary header carries them, the
        L2 err used when the file also has an ``ERR`` HDU; else the settings'
        values and the simple model.
    """
    effective_gain.update_fits_keywords(science_image)
    with fits.open(science_image) as hdul:
        values = effective_gain.effective_gain_keywords(hdul[0].header)
        has_err = "ERR" in hdul
        exptime = float(hdul[1].header["EXPTIME"])
    if values is None:
        return ScienceNoise(sca_gain, sca_readout_noise, "settings", False, exptime)
    return ScienceNoise(values[0], values[1], "effective", has_err, exptime)


def science_image_numbers(stats: dict[str, Any], exptime: float) -> dict[str, float | None]:
    """The science image's global median, data scale and saturated per cent, for ``infobitssci`` bits 6 to 8.

    Parameters
    ----------
    stats : dict
        :func:`~rapidpipe.science.difference.statistics.fits_data_statistics_with_clipping`
        on the L2 image in DN, its NaN pixels ignored, at ``[sci_image] saturation_level``.
    exptime : float
        The image's ``EXPTIME`` [s], by which the reformat scales DN to DN/s.

    Returns
    -------
    dict
        ``sciimage_gmedian`` and ``sciimage_gdatascale`` (0.5 * (p84 - p16)) [DN/s], and
        ``sciimage_percentpixsat``, the per cent of the finite pixels at or above the
        saturation level (None when no pixel is finite).
    """
    finite = int(stats["pixcount"]) - int(stats["nancount"])
    return {"sciimage_gmedian": float(stats["gmed"]) / float(exptime),
            "sciimage_gdatascale": float(stats["gsigma"]) / float(exptime),
            "sciimage_percentpixsat": 100.0 * int(stats["satcount"]) / finite if finite > 0 else None}


def stamp_infobits(image: Path, infobitssci: int, pid: int, job: int, thresholds: dict[str, Any],
                   definitions_path: Path) -> None:
    """Write ``INFOBITS``, ``DBPID``, ``JOBID`` and the ``BITnnVAL`` cards into the difference image's header.

    Parameters
    ----------
    image : pathlib.Path
        SFFT's positive difference image, before the trim gzips it.
    infobitssci : int
        Its ``diffimages.infobitssci``.
    pid : int
        Its ``diffimages.pid``.
    job : int
        The difference job.
    thresholds : dict
        The run's ``[gate]`` table with its defaults (:func:`rapidpipe.foundation.gate.thresholds`),
        whose values fill the cards' comments.
    definitions_path : pathlib.Path
        ``cdf/infobitssci.txt`` in ``[difference.paths] cfg_path``, the cards' definitions.
    """
    with fits.open(image, mode="update") as hdul:
        header = hdul[0].header
        header["INFOBITS"] = (int(infobitssci), "infobitssci, the bits BIT00VAL to BIT21VAL")
        header["DBPID"] = (int(pid), "diffimages.pid")
        header["JOBID"] = (int(job), "the difference job")
        for keyword, value, comment in infobitssci_cards(definitions_path, thresholds):
            header[keyword] = (value, comment)
        if "CHECKSUM" in header:
            hdul[0].add_checksum()


def diffimmeta_row(*, pid: int, key: dict, field: int, nsexcatsources: int, scalefacref: float,
                   gain_match: tuple[float, float, float, float], prefiltered: int | None,
                   metrics: dict[str, float],
                   refpsf_measurement: dict[str, Any] | None = None) -> dict[str, list]:
    """The difference's one ``diffimmeta`` row: its own numbers and the quality gate's.

    ``nsexcatsources`` counts both signs' SExtractor rows, and ``dxrmsfin`` and
    ``dyrmsfin`` are the gain match's measured RMS, not the uncertainty ZOGY is given
    (rapid_docs decision-diffimmeta).

    Parameters
    ----------
    pid : int
        The difference's ``diffimages`` id.
    key : dict
        The difference's ``fid`` and ``sca`` (with its ``dataset`` and ``expid``).
    field : int
        The difference image's Roman tessellation field, whose centre gives ``hp6``
        and ``hp9``; ``healpix_indexes``
        takes its RA modulo 360.
    nsexcatsources : int
        Rows of SFFT's positive and negative SExtractor catalogs together, before the
        edge cut and the prefilter.
    scalefacref : float
        The gain match's scale applied to the reference.
    gain_match : tuple of float
        The gain match's ``(dxrmsfin, dyrmsfin, dxmedianfin, dymedianfin)`` [pixels].
    prefiltered : int or None
        Positive xsources kept after the edge cut and the prefilter; None when no
        xsources were made.
    metrics : dict
        The job's metrics, from which ``n_xsources_read_positive``,
        ``n_xsources_snr_gt20``, ``usable_fraction``, ``core_fraction``,
        ``ring_fraction``, the science image's ``sciimage_gmedian``,
        ``sciimage_gdatascale``, ``sciimage_percentpixsat`` and ``sciimage_fwhm``,
        and the registration offset are read.
    refpsf_measurement : dict, optional
        The resampled reference's PSF measurement, :func:`refpsf_numbers`; its
        :data:`REFPSF_NUMBERS` are read, null where absent.

    Returns
    -------
    dict of str to list
        One-element columns under :data:`DIFFIMMETA_SCHEMA`'s names; a value the
        job could not compute is ``None``, as is ``registration_px`` unless both
        ``registration_dx_px`` and ``registration_dy_px`` were measured.
    """
    ra, dec = field_center(field)
    hp6, hp9 = healpix_indexes(ra, dec)
    dxrmsfin, dyrmsfin, dxmedianfin, dymedianfin = (float(v) for v in gain_match)
    dx, dy = metrics.get("registration_dx_px"), metrics.get("registration_dy_px")
    row = {"pid": pid, "nsexcatsources": int(nsexcatsources), "scalefacref": float(scalefacref),
           "dxrmsfin": dxrmsfin, "dyrmsfin": dyrmsfin, "dxmedianfin": dxmedianfin,
           "dymedianfin": dymedianfin, "field": field, "hp6": hp6, "hp9": hp9,
           "fid": int(key["fid"]), "sca": int(key["sca"]),
           "n_xsources_read_positive": metrics.get("n_xsources_read_positive"),
           "n_xsources_prefiltered": prefiltered,
           "n_xsources_snr_gt20": metrics.get("n_xsources_snr_gt20"),
           "usable_fraction": metrics.get("usable_fraction"),
           "registration_px": math.hypot(dx, dy) if dx is not None and dy is not None else None,
           "core_fraction": metrics.get("core_fraction"), "ring_fraction": metrics.get("ring_fraction"),
           **{name: metrics.get(name) for name in ("sciimage_gmedian", "sciimage_gdatascale",
                                                   "sciimage_percentpixsat", "sciimage_fwhm")},
           **{name: (refpsf_measurement or {}).get(name) for name in REFPSF_NUMBERS}}
    return {name: [value] for name, value in row.items()}


def refpsf_numbers(measured: refpsf.ReferencePsf | None, sci: tuple[float, float, float],
                   error: Exception | None) -> dict[str, float | int | None]:
    """The resampled reference's PSF measurement as ``diffimmeta``'s columns and bits 18 to 21's numbers.

    Under every ``[difference] reference_psf`` mode (rapid_docs decision-infobitssci-refpsf-bits).

    Parameters
    ----------
    measured : rapidpipe.science.difference.refpsf.ReferencePsf or None
        The measurement; None when it failed.
    sci : tuple of float
        The science PSF's :func:`rapidpipe.science.difference.refpsf.moments`, ``(x, y, sigma)``
        [pixels].
    error : Exception or None
        The measurement's error.

    Returns
    -------
    dict
        Each of :data:`REFPSF_NUMBERS`: ``refpsf_stars`` the stars the PSF was built from,
        ``refpsf_sigma_px`` the built stamp's sigma, ``ref_sigma_px`` the chosen stars' median
        sigma, ``sci_psf_sigma_px`` the science PSF's, ``ref_sci_sigma_ratio`` the
        stars' over the science PSF's, ``psf_centroid_offset_x_px`` and ``_y_px`` the reference
        stamp's centroid minus the science stamp's and ``psf_centroid_offset_radial_px``
        ``sqrt(x**2 + y**2)``; ``sci_star_sigma_px`` and ``ref_sci_added_variance_px2`` None,
        which :func:`added_variance` fills. When the measurement failed each is None but
        ``sci_psf_sigma_px``, and ``refpsf_stars``, which on too few stars is the stars that
        passed the cuts.
    """
    numbers: dict[str, float | int | None] = dict.fromkeys(REFPSF_NUMBERS)
    numbers["sci_psf_sigma_px"] = float(sci[2])
    if measured is None:
        if isinstance(error, refpsf.TooFewStars):
            numbers["refpsf_stars"] = int(error.stars)
        return numbers
    dx, dy = measured.centroid_px[0] - sci[0], measured.centroid_px[1] - sci[1]
    numbers.update(refpsf_stars=int(measured.stars), refpsf_sigma_px=float(measured.sigma_px),
                   ref_sigma_px=float(measured.star_sigma_px), psf_centroid_offset_x_px=float(dx),
                   psf_centroid_offset_y_px=float(dy), psf_centroid_offset_radial_px=math.hypot(dx, dy))
    if sci[2] > 0:
        numbers["ref_sci_sigma_ratio"] = float(measured.star_sigma_px / sci[2])
    return numbers


def added_variance(numbers: dict[str, Any], sci_star_sigma_px: float | None) -> dict[str, float | None]:
    """The variance the coadd and the resample added to the science stars, ``ref_sigma_px**2 - sci_star_sigma_px**2``.

    Bits 19 and 20's number (rapid_docs decision-infobitssci-refpsf-bits): variances add
    under convolution, so it does not depend on the filter as a ratio of widths does.

    Parameters
    ----------
    numbers : dict
        :func:`refpsf_numbers`; its ``ref_sigma_px`` is read.
    sci_star_sigma_px : float or None
        The median sigma of the science image's stars at the measurement's chosen stars, with
        the same stamps and moment window [pixels]; None when none was measurable.

    Returns
    -------
    dict
        ``sci_star_sigma_px`` and ``ref_sci_added_variance_px2`` [pixels^2], each None when
        not computed.
    """
    ref = numbers.get("ref_sigma_px")
    variance = None if ref is None or sci_star_sigma_px is None else float(ref ** 2 - sci_star_sigma_px ** 2)
    return {"sci_star_sigma_px": None if sci_star_sigma_px is None else float(sci_star_sigma_px),
            "ref_sci_added_variance_px2": variance}


def associate(job: JobContext, sources: pa.Table, image_field: int) -> tuple[list, dict, dict]:
    """Match the epoch's sources against their fields' objects of the dataset as they stand; write the rows.

    By the field rule (rapid_docs decision-association-by-source-field),
    the sources ``[associate]`` accepts (``flags`` equal to
    ``source_flags`` once the informational bits are cleared, ``fluxfit /
    fluxerr >= min_snr``), wherever on the image they fall, are grouped by
    their own field; one short read of the dataset's objects, of every run,
    in every such field and its neighbours (:data:`OBJECTS_SQL`), recorded exactly as the
    founding jobs it saw (the manifest's ``reads``, one ``objects`` entry
    per founding job, keyed by the dataset, which the publisher's reconcile
    takes from there; :func:`catalog_reads`); then
    :func:`rapidpipe.science.crossmatch.memory.associate_epoch`, each source
    matched against its field's and the neighbours' objects and founding in
    its own field. Writes ``objects.parquet`` (founded here, each with its
    field) and ``memberships.parquet`` (this epoch's, onto existing objects
    too) under ``job.path``; returns the manifest's ``reads``, its
    ``catalog`` (what the publisher locks and reconciles under when the job
    founded an object, and neither locks nor reads when it founded none:
    ``fields``, every field that gains an object or a membership and each
    one's neighbours) and the counts, with ``sources_out_of_field``, the accepted
    sources outside ``image_field``, the image's own.
    """
    settings = job.settings["associate"]
    radius = float(settings["match_radius"])
    wanted = int(settings["source_flags"])
    accepted = [r for r in sources.select(["sid", "expid", "mjdobs", "field", "ra", "dec", "fluxfit",
                                           "fluxerr", "flags"]).to_pylist()
                if (r["flags"] & ~INFORMATIONAL_SOURCE_FLAGS) == wanted
                and r["fluxerr"] > 0 and r["fluxfit"] / r["fluxerr"] >= float(settings["min_snr"])]
    near = _with_neighbours({r["field"] for r in accepted})
    with job.connect() as conn, conn.cursor() as cur:
        cur.execute(OBJECTS_SQL, (sky_cells(near), sorted(near), job.dataset))
        found = cur.fetchall()
        conn.commit()
    objects = {aid: (owner, ra0, dec0) for owner, aid, _, ra0, dec0 in found}
    field_of = {(owner, aid): field for owner, aid, field, _, _ in found}
    epoch = associate_epoch(objects, accepted, job=job.job, radius=radius)
    field_of.update({(job.job, r["aid"]): r["field"] for r in epoch.founded})
    # Each membership is filed under its object's field (schema.sql).
    memberships = [{**m, "field": field_of[m["object_job"], m["aid"]]} for m in epoch.memberships]
    pq.write_table(pa.Table.from_pylist(
        [{**r, "dataset": job.dataset} for r in epoch.founded],
        schema=OBJECTS_SCHEMA), job.path / "objects.parquet")
    pq.write_table(pa.Table.from_pylist(memberships, schema=MEMBERSHIPS_SCHEMA),
                   job.path / "memberships.parquet")
    touched = {m["field"] for m in memberships}
    reads = catalog_reads("objects", job.dataset, found)
    catalog = {"dataset": job.dataset,
               "fields": sorted(_with_neighbours(touched)), "radius": radius}
    counts = {**epoch.counts, "fields_read": len(near),
              "sources_out_of_field": sum(r["field"] != image_field for r in accepted)}
    return reads, catalog, counts


def xassociate(job: JobContext, xsources: pa.Table) -> tuple[list, dict, dict]:
    """Cross-match the epoch's xsources against their fields' xobjects of the dataset; write the rows.

    :func:`associate` for the xsources (:mod:`rapidpipe.science.crossmatch.xsources`):
    the xsources whose SExtractor ``flags`` equal ``[associate]
    xsource_flags``, both signs, are matched within ``match_radius`` against
    the dataset's xobjects of every run in their fields and those fields' neighbours
    (:data:`XOBJECTS_SQL`, the read recorded as one ``xobjects`` input per
    founding job, :func:`catalog_reads`), each founding in its own field with its
    ``fluxap`` as ``flux0``. Writes ``xobjects.parquet`` and
    ``xmemberships.parquet`` under ``job.path`` (each membership filed under
    its xobject's field); returns the manifest's ``reads``, its ``xcatalog``
    (the fields the publisher locks and reconciles the xobjects under when
    the job founded an xobject, and neither locks nor reads when it founded
    none) and the counts.
    """
    settings = job.settings["associate"]
    radius = float(settings["match_radius"])
    rows = accepted_xsources(
        xsources.select(["xsid", "expid", "mjdobs", "field", "ra", "dec", "fluxap", "flags"]).to_pylist(),
        int(settings["xsource_flags"]))
    near = _with_neighbours({r["field"] for r in rows})
    with job.connect() as conn, conn.cursor() as cur:
        cur.execute(XOBJECTS_SQL, (sky_cells(near), sorted(near), job.dataset))
        found = cur.fetchall()
        conn.commit()
    xobjects = {xaid: (owner, ra0, dec0) for owner, xaid, _, ra0, dec0 in found}
    field_of = {(owner, xaid): field for owner, xaid, field, _, _ in found}
    epoch = xassociate_epoch(xobjects, rows, job=job.job, radius=radius)
    field_of.update({(job.job, r["xaid"]): r["field"] for r in epoch.founded})
    memberships = [{**m, "field": field_of[m["object_job"], m["xaid"]]} for m in epoch.memberships]
    pq.write_table(pa.Table.from_pylist(
        [{**r, "dataset": job.dataset} for r in epoch.founded],
        schema=XOBJECTS_SCHEMA), job.path / "xobjects.parquet")
    pq.write_table(pa.Table.from_pylist(memberships, schema=XMEMBERSHIPS_SCHEMA),
                   job.path / "xmemberships.parquet")
    reads = catalog_reads("xobjects", job.dataset, found)
    xcatalog = {"dataset": job.dataset,
                "fields": sorted(_with_neighbours({m["field"] for m in memberships})),
                "radius": radius}
    return reads, xcatalog, {**epoch.counts, "fields_read": len(near)}


def catalog_reads(product: str, dataset: str, found: list[tuple]) -> list[dict]:
    """The manifest's ``reads`` of one catalogue read: one input per founding job it saw.

    ``found`` is :data:`OBJECTS_SQL`'s or :data:`XOBJECTS_SQL`'s rows,
    ``(job, aid, field, ra0, dec0)``. Each founding job with a row among them
    is one ``product`` input keyed ``{"dataset": dataset}``, in job order,
    however many fields its rows were read in (rapid_docs difference.md,
    Association): lineage and the publisher's reconcile need the founding
    jobs alone, and the manifest's ``association`` and ``xassociation`` count
    the fields read (``fields_read``).
    """
    return [{"product": product, "key": {"dataset": dataset}, "source_job": owner}
            for owner in sorted({row[0] for row in found})]


def _with_neighbours(fields: set[int]) -> set[int]:
    """``fields`` and every field sharing an edge or a corner with one of them."""
    return set(fields).union(*(field_neighbours(f) for f in fields))


def _measure_reference_psf(kit: Toolkit, reference: Path, coverage: Path, thresh: float,
                           science_psf: Path, target: Path, mode: str = "measured",
                           precomputed: dict | None = None,
                           ) -> tuple[dict, dict, refpsf.ReferencePsf, refpsf.ReferencePsf | None]:
    """Measure the resampled reference's PSF and write the reference PSF the differencers get into ``target``.

    The PSF is measured under every mode, its failure being ``infobitssci`` bit 12
    (rapid_docs decision-infobitssci-gate). ``"measured"`` gives the differencers the
    measurement and, on any measurement error, falls back to the bound set's row
    ``precomputed`` when there is one and to the science PSF when there is none;
    ``"science"`` writes the science PSF; ``"precomputed"`` writes the bound set's row.

    Parameters
    ----------
    kit : Toolkit
        The stage's tools; ``kit.reference_psf`` measures.
    reference, coverage : pathlib.Path
        The resampled, background-subtracted reference and its coverage map.
    thresh : float
        The coverage a usable pixel reaches.
    science_psf : pathlib.Path
        The normalised science PSF.
    target : pathlib.Path
        Where the reference PSF is written.
    mode : str
        ``[difference] reference_psf``.
    precomputed : dict or None
        The bound reference ``psfs`` row (``psfid``, ``filename``, ``checksum``, ``psf_set``).

    Returns
    -------
    tuple
        The manifest's ``refpsf`` record, the metrics, the measurement the differencers were
        given (no stars when none was used), and the measurement whatever was given (None
        when it failed). The record's ``measure_error`` is the measurement's error, None
        or absent when it succeeded; ``measured_stars`` and ``measured_sigma_px`` are the
        measurement's under ``"science"`` and ``"precomputed"``; ``measurement`` is
        :func:`refpsf_numbers` under every mode, and the metrics hold it, less its Nones,
        when ``"measured"`` used the measurement.

    Raises
    ------
    CommandExit
        Exit 65: a set's file missing, not its checksum or not the science PSF's shape;
        a failed fallback carries both errors.
    """
    if mode not in REFERENCE_PSF_MODES:
        raise ValueError(f"[difference] reference_psf is {mode!r}, not one of {REFERENCE_PSF_MODES}")
    if mode == "precomputed" and precomputed is None:
        raise _rejected('[difference] reference_psf = "precomputed" but the job names no reference psfs row')
    start = time.perf_counter()
    science = fits.getdata(science_psf, 0).astype(float)
    sci = refpsf.moments(science / science.sum())
    image = fits.getdata(reference, 0)
    usable = fits.getdata(coverage, 0) >= thresh
    try:
        measured, failure = kit.reference_psf(image, usable, science), None
    except Exception as exc:  # noqa: BLE001 - any failure is bit 12, never the job's end
        measured, failure = None, exc
    del image, usable
    error = None if failure is None else str(failure) or type(failure).__name__
    if failure is not None:
        logger.warning("reference PSF: the measurement on the resampled reference failed (%s)", error)
    numbers = refpsf_numbers(measured, sci, failure)
    if mode != "measured":
        outcome = ({"measure_error": error} if measured is None else
                   {"measure_error": None, "measured_stars": measured.stars,
                    "measured_sigma_px": measured.sigma_px})
        outcome["measurement"] = numbers
        if mode == "science":
            return (*_science_psf(science, sci, target, start, {"mode": "science", **outcome}), measured)
        return (*_precomputed_psf(precomputed, science, sci, target, start, {"mode": "precomputed", **outcome}),
                measured)
    if measured is None:
        if precomputed is None:
            logger.warning("reference PSF: no reference_psf_set to fall back to; the science PSF")
            return (*_science_psf(science, sci, target, start,
                                  {"mode": "measured", "fallback": True, "fallback_psf": "science",
                                   "measure_error": error, "measurement": numbers}), None)
        logger.warning("reference PSF: falling back to set %s, psfs %d", precomputed["psf_set"], precomputed["psfid"])
        try:
            return (*_precomputed_psf(precomputed, science, sci, target, start,
                                      {"mode": "measured", "fallback": True, "fallback_psf": "set",
                                       "measure_error": error, "measurement": numbers}), None)
        except Exception as fallback_exc:
            logger.error("reference PSF: the measurement failed (%s) and so did the fallback (%s)",
                         error, fallback_exc)
            raise CommandExit(int(ExitCode.INPUT_REJECTED),
                              f"{fallback_exc}; the measurement before it: {error}") from fallback_exc
    header = fits.Header()
    header["PSFKIND"] = ("refimage_psf", "measured on the resampled reference")
    header["OVERSAMP"] = (1, "detector pixels")
    header["NSTARS"] = (measured.stars, "stars the ePSF was built from")
    header["PSFSIG"] = (round(measured.sigma_px, 4), "second-moment sigma within 4 px, px")
    fits.PrimaryHDU(measured.stamp.astype("float32"), header).writeto(target)
    seconds = round(time.perf_counter() - start, 3)
    logger.info("reference PSF: %d stars of %d detections, sigma %.3f px (science %.3f), %.1f s",
                measured.stars, measured.detections, measured.sigma_px, sci[2], seconds)
    record = {"mode": "measured", "stars": measured.stars, "detections": measured.detections,
              "passed_cuts": measured.passed_cuts, "seconds": seconds,
              "centroid_px": list(measured.centroid_px), "science_centroid_px": [sci[0], sci[1]],
              "measure_error": None, "measurement": numbers}
    if precomputed is not None:
        record.update(psf_set=precomputed["psf_set"], fallback=False)
    metrics = {name: value for name, value in numbers.items() if value is not None}
    return record, metrics, measured, measured


def _science_psf(science: np.ndarray, sci: tuple[float, float, float], target: Path, start: float,
                 record: dict) -> tuple[dict, dict, refpsf.ReferencePsf]:
    """Write the science PSF as the reference PSF, under ``"science"`` or as ``"measured"``'s last fallback.

    Parameters
    ----------
    science : numpy.ndarray
        The science PSF's stamp.
    sci : tuple of float
        Its :func:`~rapidpipe.science.difference.refpsf.moments`.
    target : pathlib.Path
        Where the reference PSF is written.
    start : float
        ``time.perf_counter()`` when the reference PSF's step began.
    record : dict
        The manifest's ``refpsf`` record so far; ``seconds`` is added.

    Returns
    -------
    tuple
        The record, the metrics (``sci_psf_sigma_px``) and an empty measurement.
    """
    header = fits.Header()
    header["PSFKIND"] = ("refimage_psf", "the science PSF, [difference] reference_psf")
    header["OVERSAMP"] = (1, "detector pixels")
    fits.PrimaryHDU((science / science.sum()).astype("float32"), header).writeto(target)
    logger.info("reference PSF: the science PSF ([difference] reference_psf = %s)", record["mode"])
    none = refpsf.ReferencePsf(stamp=science / science.sum(), stars=0, detections=0,
                               passed_cuts=0, sigma_px=sci[2], centroid_px=(sci[0], sci[1]),
                               star_sigma_px=float("nan"))
    return ({**record, "seconds": round(time.perf_counter() - start, 3)}, {"sci_psf_sigma_px": sci[2]}, none)


def _precomputed_psf(row: dict, science: np.ndarray, sci: tuple[float, float, float], target: Path,
                     start: float, record: dict) -> tuple[dict, dict, refpsf.ReferencePsf]:
    """Write the bound reference ``psfs`` row's file, checked and normalised, into ``target``.

    Parameters
    ----------
    row : dict
        The reference ``psfs`` row: ``psfid``, ``filename``, ``checksum`` and ``psf_set``.
    science : numpy.ndarray
        The science PSF's stamp, whose shape the file must have.
    sci : tuple of float
        The science stamp's :func:`~rapidpipe.science.difference.refpsf.moments`.
    target : pathlib.Path
        Where the reference PSF is written.
    start : float
        The step's ``time.perf_counter()`` start.
    record : dict
        The manifest record's mode fields, completed here.

    Returns
    -------
    tuple
        The manifest's ``refpsf`` record, the metrics, and an empty measurement.

    Raises
    ------
    CommandExit
        Exit 65 when the file is missing, its MD5 is not the row's checksum, or it is not an odd
        square the science PSF's size with a positive finite sum.
    """
    where = f"reference psfs {row['psfid']} of set {row['psf_set']!r} ({row['filename']})"
    try:
        path = get(row["filename"])
        digest = hashlib.md5(path.read_bytes()).hexdigest()
    except FileNotFoundError as exc:
        raise _rejected(f"{where}: no such file") from exc
    if digest != row["checksum"]:
        raise _rejected(f"{where}: MD5 {digest} is not the row's checksum {row['checksum']}")
    stamp = np.asarray(fits.getdata(path, 0), dtype=float)
    size = science.shape[0]
    if stamp.shape != science.shape or stamp.shape != (size, size) or size % 2 == 0:
        raise _rejected(f"{where}: shape {stamp.shape} is not the science PSF's odd square {science.shape}")
    total = stamp.sum()
    if not np.isfinite(total) or total <= 0:
        raise _rejected(f"{where}: its sum {total} is not positive and finite")
    stamp = stamp / total
    header = fits.Header()
    header["PSFKIND"] = ("refimage_psf", "the precomputed reference PSF set's")
    header["PSFSET"] = (row["psf_set"], "[difference] reference_psf_set")
    header["PSFID"] = (row["psfid"], "the psfs row")
    header["OVERSAMP"] = (1, "detector pixels")
    fits.PrimaryHDU(stamp.astype("float32"), header).writeto(target, overwrite=True)
    moments = refpsf.moments(stamp)
    logger.info("reference PSF: set %s, psfs %d, sigma %.3f px (science %.3f)",
                row["psf_set"], row["psfid"], moments[2], sci[2])
    record = {**record, "psf_set": row["psf_set"],
              "psfs": {k: row[k] for k in ("psfid", "filename", "checksum")},
              "seconds": round(time.perf_counter() - start, 3)}
    metrics = {"refpsf_sigma_px": moments[2], "sci_psf_sigma_px": sci[2],
               "psf_centroid_offset_x_px": moments[0] - sci[0],
               "psf_centroid_offset_y_px": moments[1] - sci[1]}
    none = refpsf.ReferencePsf(stamp=stamp, stars=0, detections=0, passed_cuts=0, sigma_px=moments[2],
                               centroid_px=(moments[0], moments[1]), star_sigma_px=float("nan"))
    return record, metrics, none


def _reference_on_grid(reference_sky: list, header) -> tuple[np.ndarray, np.ndarray]:
    """The reference mosaic catalog's positions on the science grid and their rows.

    ``reference_sky`` rows are :data:`REFERENCE_CATALOG_COLUMNS`; a row that
    does not map is dropped. Returns ``(xy, rows)``, both ``(n, ...)`` floats.
    """
    if not reference_sky:
        return np.empty((0, 2)), np.empty((0, len(REFERENCE_CATALOG_COLUMNS)))
    rows = np.array(reference_sky, dtype=float)
    cx, cy = WCS(header).all_world2pix(rows[:, 0], rows[:, 1], 0)
    inside = np.isfinite(cx) & np.isfinite(cy)
    return np.column_stack([cx[inside], cy[inside]]), rows[inside]


def flag_bright_footprint(sources: pa.Table, reference_xy: np.ndarray, reference_rows: np.ndarray,
                          zero_point: float) -> tuple[pa.Table, np.ndarray]:
    """Set :data:`SOURCE_FLAG_BRIGHT_FOOTPRINT` on the sources in a bright reference source's footprint.

    The bright reference sources are the mosaic catalog's rows of aperture
    S/N above :data:`rapidpipe.science.difference.metrics.FOOTPRINT_SNR`,
    their radii :func:`~rapidpipe.science.difference.metrics.footprint_radii`
    on the reference's ``zero_point``. Nothing is dropped. Returns the table
    and the per-source mask.
    """
    flux, aperture, aperture_err = (reference_rows[:, i] for i in (2, 3, 4))
    with np.errstate(divide="ignore", invalid="ignore"):
        bright = (aperture_err > 0) & (aperture / aperture_err > quality.FOOTPRINT_SNR)
    columns = sources.to_pydict()
    inside = quality.bright_footprint(
        np.asarray(columns["xfit"], dtype=float), np.asarray(columns["yfit"], dtype=float),
        reference_xy[bright], quality.footprint_radii(flux[bright], zero_point))
    flags = np.asarray(columns["flags"]).astype(np.int64)
    flags[inside] |= SOURCE_FLAG_BRIGHT_FOOTPRINT
    index = sources.schema.get_field_index("flags")
    flagged = pa.array(flags, type=sources.schema.field(index).type)
    return sources.set_column(index, sources.schema.field(index), flagged), inside


def _catalog_stars(reference_sky: list, header, reference: np.ndarray, science: np.ndarray,
                   holes: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """The metrics' star rows when no reference PSF was measured, from the reference mosaic's catalog.

    ``reference_sky`` rows are :data:`REFERENCE_CATALOG_COLUMNS`, mapped onto
    the science grid of ``header`` (:func:`_reference_on_grid`) and kept on
    ``reference``'s pixels. Returns ``(found, stars_xy)`` as
    :class:`~rapidpipe.science.difference.refpsf.ReferencePsf` has them:
    ``(x, y, FLUX_AUTO)`` rows, and the registration stars, the ones
    :func:`~rapidpipe.science.difference.metrics.residual_stars` chooses on
    ``reference``, the resampled reference, and ``science``, past any with one
    of ``holes`` in its core in either. The refpsf finder gives a
    confusion-limited field no stars (the GBTDS overlay's comment); its
    catalog still has them. Both empty when no row maps.
    """
    xy, rows = _reference_on_grid(reference_sky, header)
    ny, nx = reference.shape
    on = (xy[:, 0] >= 0) & (xy[:, 0] < nx) & (xy[:, 1] >= 0) & (xy[:, 1] < ny)
    found = np.column_stack([xy[on], rows[on, 2]])
    stars = quality.residual_stars(found, reference.shape, reference, holes, science)
    return found, np.asarray(stars, dtype=float).reshape(-1, 2)


def _quality_metrics(metrics: dict, found: np.ndarray, holes: np.ndarray, *, thresh: float,
                     candidates: int, sources: pa.Table, catalog: pa.Table, in_footprint: np.ndarray,
                     gainmatched_reference: Path, difference: Path, coverage: Path,
                     reference_xy: np.ndarray) -> list[dict]:
    """Add :mod:`rapidpipe.science.difference.metrics`' numbers to ``metrics``.

    Reads the job's own published files back from its work directory, all
    on the science grid; ``found`` the star rows ``(x, y, flux)`` the
    residual stars and the ring count read (the reference PSF measurement's
    finder stars, or :func:`_catalog_stars`'), ``holes`` the pixels no residual
    star may have in its core, ``reference_xy`` the reference
    mosaic catalog mapped onto it, ``catalog`` the uncapped PSF-fit catalog and
    ``in_footprint`` the kept sources' bright-footprint mask. Returns the
    residual stars with their positions, which the manifest records beside
    the metrics for a reader's gallery.
    """
    diff = fits.getdata(difference, 0).astype(float)
    cov = fits.getdata(coverage, 0)
    gainmatched = fits.getdata(gainmatched_reference, 0).astype(float)
    metrics["usable_fraction"] = quality.usable_fraction(diff, cov, thresh)
    metrics["n_candidates"] = int(candidates)
    stars = quality.residual_stars(found, diff.shape, gainmatched, holes)
    residual = quality.residuals(gainmatched, diff, stars)
    metrics.update(residual)
    columns = sources.to_pydict()
    flux = np.asarray(columns["fluxfit"], dtype=float)
    flux_err = np.asarray(columns["fluxerr"], dtype=float)
    metrics.update(quality.source_counts(
        np.asarray(columns["xfit"], dtype=float), np.asarray(columns["yfit"], dtype=float),
        flux, flux_err, reference_xy if len(reference_xy) else None))
    metrics.update(quality.footprint_counts(in_footprint, flux, flux_err))
    ux, uy, uflux, uerr = (catalog.column(n).to_numpy().astype(float)
                           for n in ("x_fit", "y_fit", "flux_fit", "flux_err"))
    metrics["n_sources_near_bright_px"] = quality.near_bright_count(ux, uy, gainmatched)
    ring = quality.ring_count(ux, uy, uflux, uerr, found)
    if ring is not None:
        metrics["n_sources_ring_snr_gt20"] = ring
    return [{"x": round(x, 2), "y": round(y, 2)} for x, y in stars]


def trim(work_dir: Path, images: list[str], others: list[str], plain: list[str] = ()) -> dict[str, Any]:
    """Keep only ``images``, gzipped, and ``others`` and the FITS files ``plain`` as they are in
    ``work_dir``; remove every other file.

    Returns what the manifest records: the kept names (``files``, the list
    the packet stage reads its neighbours' names from) and the bytes and
    seconds of the gzip, the plain files' bytes, and the bytes removed.
    """
    start = time.perf_counter()
    unzipped = gzipped = 0
    for name in images:
        unzipped += (work_dir / name).stat().st_size
        gzip_file(work_dir / name, work_dir / (name + ".gz"), GZIP_LEVEL)
        (work_dir / name).unlink()
        gzipped += (work_dir / (name + ".gz")).stat().st_size
    plain_bytes = sum((work_dir / name).stat().st_size for name in plain)
    keep = {name + ".gz" for name in images} | set(others) | set(plain)
    removed = nfiles = 0
    for path in sorted(work_dir.iterdir()):
        if path.name in keep:
            continue
        files = [path] if path.is_symlink() or not path.is_dir() else [
            f for f in path.rglob("*") if not f.is_dir() or f.is_symlink()]
        removed += sum(f.lstat().st_size for f in files)
        nfiles += len(files)
        if path.is_dir() and not path.is_symlink():
            shutil.rmtree(path)
        else:
            path.unlink()
    return {"files": sorted(keep), "fits_bytes": unzipped, "fits_gz_bytes": gzipped,
            "plain_fits_bytes": plain_bytes,
            "gzip_s": round(time.perf_counter() - start, 3), "removed_files": nfiles,
            "removed_bytes": removed}


#: A PSF-fit catalog with no rows, for an image whose catalog was not produced.
_EMPTY_CATALOG = pa.table({name: pa.array([], pa.float64()) for name in (
    "id", "ra", "dec", "x_fit", "y_fit", "flux_fit", "x_err", "y_err", "flux_err",
    "n_pixels_fit", "qfit", "cfit", "reduced_chi2", "flags", "sharpness", "roundness1",
    "roundness2", "n_pixels", "peak")})


def _md5_of_file(path: Path) -> str:
    digest = hashlib.md5()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _restore_nans(path: Path, nan_indices_sciimage, nan_indices_refimage) -> None:
    if nan_indices_sciimage:
        repair.restore_nans(path, nan_indices_sciimage)
    if nan_indices_refimage:
        repair.restore_nans(path, nan_indices_refimage)


# ----------------------------------------------------------------------
# SFFT and naive
# ----------------------------------------------------------------------


def _run_sfft(*, kit, work_dir, settings, seed, science_image_filename,
              filename_bkg_subbed_science_image, gainmatched_reference, resampled_cov_map,
              nan_indices, scigainmatch_catalog, refgainmatch_catalog, science_psf,
              reference_psf, reformatted_science_image, gain_times_exptime,
              thresh, science_err=None, rb=None, with_xsources=False,
              fit_psf: str | None = None, flag_image: str | None = None) -> tuple[dict[str, str], _Catalogs]:
    """Run SFFT, then mask its difference and make both signs' catalogs.

    A nonzero exit raises :class:`~rapidpipe.science.difference.tools.ToolFailed`: SFFT is
    the published differencer.

    Parameters
    ----------
    kit : Toolkit
        The tool runner and the stand-ins tests replace.
    work_dir : pathlib.Path
        The job's working directory; every file name below is in it.
    settings : dict
        The run's ``[difference]`` table. Empty ``[sfft] python_cmd`` means
        the stage's own interpreter, as ``[paths] python`` does for ZOGY;
        empty ``activate_cmd`` means no activation (``sfft.shell_command``).
    seed : int
        The clipped statistics' seed.
    science_image_filename : str
        The L2 science image, whose name selects the RimTimSim exceptions.
    filename_bkg_subbed_science_image, gainmatched_reference : str
        SFFT's two inputs: the background-subtracted science image and the
        resampled, gain-matched reference.
    resampled_cov_map : str
        The resampled reference coverage map the difference is masked with.
    nan_indices : tuple
        The science and reference NaN positions zeroed before SFFT, restored after.
    scigainmatch_catalog, refgainmatch_catalog : str
        The gain-match SExtractor catalogs SFFT may select its stars from.
    science_psf, reference_psf : str
        The two images' PSFs.
    reformatted_science_image : str
        The image whose WCS gives the catalogs' sky positions.
    gain_times_exptime : float
        The gain times the exposure time [e- per DN/s], for the uncertainty
        image: the effective gain's when intake derived one, else ``sca_gain``'s.
    thresh : float
        The coverage threshold below which the difference is masked.
    science_err : pathlib.Path or None
        The reformatted L2 err image (DN/s) whose source variance is the
        uncertainty image's science term
        (:func:`~rapidpipe.science.difference.uncertainty.compute_diffimage_uncertainty`);
        None for the simple model's.
    rb : tuple or None
        ``(classifier, filter)``: the real/bogus columns are added to both
        PSF-fit catalogs (:func:`_score_rb`) from the background-subtracted
        science image, the gain-matched reference and the image each catalog
        was fitted on, the negated difference for the negative one; an empty catalog is not
        scored. ``None`` scores nothing.
    with_xsources : bool
        Add the extra columns to both SExtractor catalogs, and their
        real/bogus scores (:func:`_xsources_columns`).
    fit_psf : str or None
        The staged oversampled stamp the PSF-fit catalogs and the xsources fit
        with under ``[psf] fit_model = "oversampled"``; None fits SFFT's
        difference PSF.

    Returns
    -------
    names : dict of str
        SFFT's file names (``diffimage``, ``diffimage_unc``, ``diffpsf``, ...).
    catalogs : _Catalogs
        Both signs' catalog outcomes: counts, parquet files, outcome bits,
        the real/bogus summaries (``rb``, ``rb_negative``) and the xsources.
    """
    s = settings["sfft"]
    crossconv_flag = bool(s["crossconv_flag"])
    if "rimtimsim" in science_image_filename:
        crossconv_flag = False
    names = sfft.sfft_file_names(crossconv_flag)
    python_cmd = s["python_cmd"] or sys.executable

    sfft_cmd = sfft.build_sfft_command_args(
        python_cmd, s["sfft_code"], filename_bkg_subbed_science_image,
        gainmatched_reference, scigainmatch_catalog, refgainmatch_catalog,
        science_psf, reference_psf, names["scisegm"], names["refsegm"],
        science_image_filename, crossconv_flag,
        s["sfft_bsmask_value"], s["sfft_bsmask_radius"],
        bool(s["sfft_use_gainmatch_catalogs"]), bool(s["sfft_use_segmentation"]),
        # An older run's body lacks the kernel-fit masking keys: off, as empty is.
        s.get("sfft_zero_margin", ""), s.get("sfft_bsmask_isoarea", ""), s.get("sfft_bsmask_isofactor", ""))
    # Checked like every tool: SFFT is the published differencer, so no fallback to ZOGY.
    with step("sfft_solve"):
        sfft.run_sfft(kit.runner, sfft.shell_command(s["activate_cmd"], sfft_cmd), cwd=work_dir)

    def w(name: str) -> Path:
        return work_dir / name

    diffimage = names["diffimage"]
    cconvdiff = names["cconvdiff"]
    # Mask SFFT's images with the resampled coverage map and
    # restore the zeroed NaNs, as for ZOGY and naive. SFFT writes the final
    # "_masked" names, so each is renamed "_unmasked" and masked back.
    with step("sfft_mask"):
        for name in [diffimage] + ([cconvdiff] if crossconv_flag else []):
            unmasked = name.replace("_masked.fits", "_unmasked.fits")
            w(name).replace(w(unmasked))
            masking.mask_difference_image_with_resampled_reference_cov_map(
                w(unmasked), w(resampled_cov_map), w(name), thresh)
            _restore_nans(w(name), *nan_indices)

        diffimage_negative = diffimage.replace(".fits", "_negative.fits")
        scale_image_data(w(diffimage), -1.0, w(diffimage_negative))
        cconvdiff_negative = cconvdiff.replace(".fits", "_negative.fits")
        if crossconv_flag:
            scale_image_data(w(cconvdiff), -1.0, w(cconvdiff_negative))

        diffimage_unc = names["diffimage_unc"]
        uncertainty.compute_diffimage_uncertainty(
            gain_times_exptime, w(filename_bkg_subbed_science_image), w(gainmatched_reference),
            w(resampled_cov_map), thresh, w(diffimage), w(diffimage_unc), seed=seed,
            science_err_filename=science_err)

    # Detection is on the cross-convolved image when crossconv_flag is set,
    # and the negative catalog is named after its detection image.
    detection, detection_negative = (
        (cconvdiff, cconvdiff_negative) if crossconv_flag else (diffimage, diffimage_negative))
    psfcat_table = settings["psfcat_diffimage"]
    with step("sfft_catalogs"):
        catalogs = _run_catalogs(
            differencer="sfft", kit=kit, work_dir=work_dir, settings=settings,
            positive={"detection": detection, "input": diffimage,
                      "catalog": detection.replace(".fits", ".txt")},
            negative={"detection": detection_negative, "input": diffimage_negative,
                      "catalog": detection_negative.replace(".fits", ".txt")},
            weight_image=diffimage_unc, psf_image=fit_psf or names["diffpsf"],
            sky_coords_image=reformatted_science_image,
            psfcat_names={"catalog": psfcat_table["output_sfft_psfcat_filename"],
                          "finder": psfcat_table["output_sfft_psfcat_finder_filename"],
                          "residual": psfcat_table["output_sfft_psfcat_residual_filename"]},
            override_weight_type_and_filter=True, write_parquet=True,
            overrides=sextractor.detection_overrides(
                settings["sextractor_diffimage_sfft"], crossconv_flag, settings["paths"]["cfg_path"]),
            seed=seed, flag_image=flag_image)
    # SFFT's files to keep: the solution and the negative images; the difference, its uncertainty and PSF are kept anyway.
    catalogs.files += [names["soln"], diffimage_negative] + (
        [cconvdiff, cconvdiff_negative] if crossconv_flag else [])
    # sumrat, nneg and nbad on every SFFT PSF-fit source, before the
    # cap, each catalog with the image its sources are positive in.
    start = time.perf_counter()
    with step("pixel_columns"):
        for sign, image in (("positive", diffimage), ("negative", diffimage_negative)):
            if catalogs.parquet[sign]:
                columns.add_pixel_columns(w(catalogs.parquet[sign]), w(image), settings)
    catalogs.pixel_columns_s = round(time.perf_counter() - start, 3)
    if rb is not None:
        classifier, filter_name = rb
        for sign, image in (("positive", diffimage), ("negative", diffimage_negative)):
            # An empty catalog is not scored, as the xsources' is not.
            if catalogs.parquet[sign] and pq.read_metadata(w(catalogs.parquet[sign])).num_rows:
                summary = _score_rb(classifier, filter_name, w(catalogs.parquet[sign]),
                                    w(filename_bkg_subbed_science_image), w(gainmatched_reference),
                                    w(image))
                setattr(catalogs, "rb" if sign == "positive" else "rb_negative", summary)
    if with_xsources:
        catalogs.xsources = _xsources_columns(
            kit, work_dir, settings, rb,
            {"positive": (detection.replace(".fits", ".txt"), diffimage),
             "negative": (detection_negative.replace(".fits", ".txt"), diffimage_negative)},
            uncertainty_image=diffimage_unc, psf_image=fit_psf or names["diffpsf"],
            science=filename_bkg_subbed_science_image, reference=gainmatched_reference)
        if catalogs.xsources is not None:
            catalogs.files += catalogs.xsources["files"]
    return names, catalogs


def _xsources_columns(kit, work_dir: Path, settings: dict[str, Any], rb, signs: dict[str, tuple[str, str]],
                      *, uncertainty_image: str, psf_image: str, science: str,
                      reference: str) -> dict[str, Any] | None:
    """The extra columns of both SFFT SExtractor catalogs, and their real/bogus scores.

    Parameters
    ----------
    kit : Toolkit
        The stage's tools.
    work_dir : pathlib.Path
        The job's working directory.
    settings : dict
        The ``[difference]`` table.
    rb : tuple or None
        ``(classifier, filter)``, or None to score nothing.
    signs : dict
        ``positive`` and ``negative``, each the catalog's file and the image
        its sources are positive in (the negated difference for the negative).
    uncertainty_image, psf_image, science, reference : str
        The difference image's uncertainty and PSF, the background-subtracted
        science image and the resampled gain-matched reference.

    Returns
    -------
    dict
        ``catalogs`` and ``extra`` by sign (:func:`xsources.extra_columns`,
        ``rb_score`` and ``rb_label`` added when scored), ``fitted`` and
        ``scored`` counts by sign, each scored sign's :func:`_score_rb` summary
        as ``rb``, the image's ``naxis``, the ``seconds`` and ``files``, the
        Parquet copies written; None when neither sign's catalog was made. A
        sign with no catalog reads no rows. Each made catalog gets its extra
        columns appended (:func:`xsources.append_catalog_columns`) and its
        Parquet copy (:func:`xsources.catalog_parquet`).
    """
    start = time.perf_counter()
    error = fits.getdata(work_dir / uncertainty_image, 0)
    psf_data, psf_header = fits.getdata(work_dir / psf_image, 0, header=True)
    oversampling = psfmodel.oversampling(psf_header)
    out: dict[str, Any] = {"catalogs": {}, "extra": {}, "fitted": {}, "scored": {}, "rb": {}, "files": []}
    read = {sign: xsources.read_catalog(work_dir / name) for sign, (name, _) in signs.items()
            if (work_dir / name).exists()}
    if not read:
        return None
    for sign, (catalog_name, image) in signs.items():
        # A sign whose SExtractor catalog was not made (infobitssci) has no rows: the other's columns.
        catalog = read[sign] if sign in read else next(iter(read.values()))[:0]
        data = fits.getdata(work_dir / image, 0)
        with step("xsources_fit"):
            extra, fitted = xsources.extra_columns(catalog, data, error, psf_data, settings,
                                                   oversampling=oversampling)
        out["fitted"][sign] = fitted
        if rb is not None and len(catalog):
            classifier, filter_name = rb
            path = work_dir / f"xsources_{sign}_rb.parquet"
            pq.write_table(xsources.rb_input(extra), path)
            summary = _score_rb(classifier, filter_name, path, work_dir / science,
                                work_dir / reference, work_dir / image)
            scored = pq.read_table(path, columns=["rb_score", "rb_label"])
            extra["rb_score"] = scored.column("rb_score").to_numpy(zero_copy_only=False).astype(float)
            extra["rb_label"] = scored.column("rb_label").to_numpy(zero_copy_only=False).astype(float)
            out["scored"][sign] = summary["scored"]
            out["rb"][sign] = summary
            path.unlink()
        out["catalogs"][sign] = catalog
        out["extra"][sign] = extra
        out["naxis"] = (data.shape[1], data.shape[0])
        if sign in read:
            # Every source, before the prefilter; the Parquet copy beside it.
            xsources.append_catalog_columns(work_dir / catalog_name, extra)
            parquet = catalog_name.replace(".txt", ".parquet")
            pq.write_table(xsources.catalog_parquet(catalog, extra), work_dir / parquet)
            out["files"].append(parquet)
    out["seconds"] = round(time.perf_counter() - start, 3)
    return out


def xsources_set(found: dict[str, Any], settings: dict[str, Any], key: dict, pid: int,
                 mjdobs: float) -> tuple[pa.Table, dict[str, Any]]:
    """The job's two SExtractor catalogs, cut and mapped: the set's ``xsources`` rows and counts.

    Parameters
    ----------
    found : dict
        :func:`_xsources_columns`' result.
    settings : dict
        The ``[difference]`` table, whose ``xsources_database_prefilter`` holds the cuts.
    key : dict
        The set's ``dataset``, ``expid``, ``sca`` and ``fid``.
    pid : int
        The difference-image row.
    mjdobs : float
        The exposure's MJD-OBS.

    Returns
    -------
    tuple
        The rows, positive first, as the parquet table the publisher loads;
        and what the manifest records: rows read and kept, fitted and scored,
        by sign, and the seconds.
    """
    f = xsources.prefilter_table(settings)
    thresholds = {"sumrat": xsources.threshold(f, "sumrat_prefilter_threshold"),
                  "rb": xsources.threshold(f, "rb_prefilter_threshold"),
                  "snr": xsources.threshold(f, "snr_prefilter_threshold")}
    naxis1, naxis2 = found["naxis"]
    parts, record = [], {"read": {}, "kept": {}, "fitted": found["fitted"],
                         "scored": found["scored"], "seconds": found["seconds"]}
    for sign in ("positive", "negative"):
        rows, read = xsources.xsource_rows(
            found["catalogs"][sign], found["extra"][sign], isdiffpos=sign == "positive", key=key,
            pid=pid, mjdobs=mjdobs, naxis1=naxis1, naxis2=naxis2, thresholds=thresholds)
        parts.append(rows)
        record["read"][sign], record["kept"][sign] = read, len(rows["num"])
    return xsources.xsources_table(parts), record


def _score_rb(classifier, filter_name: str, catalog: Path, science: Path, reference: Path,
              difference: Path) -> dict[str, Any]:
    """``classifier``'s scored catalog in place of ``catalog``
    (:func:`rapidpipe.science.difference.realbogus.add_rb_columns`); its summary, with the
    call's seconds.

    The scored catalog must hold the catalog's ids in its order: scoring
    selects nothing (a mismatch raises ``RuntimeError``).
    """
    output = catalog.with_name(catalog.stem + "_rubrat.parquet")
    before_counts = dict(classifier.model.counts)
    start = time.perf_counter()
    with step("rb"):
        summary = realbogus.add_rb_columns(catalog, output, science, reference, difference,
                                           filter_name, classifier)
    seconds = round(time.perf_counter() - start, 3)
    session = {k: classifier.model.counts[k] - before_counts[k] for k in before_counts}
    before = pq.read_table(catalog, columns=["id"]).column("id")
    after = pq.read_table(output, columns=["id"]).column("id")
    if not before.equals(after):
        raise RuntimeError(f"{output.name}: {len(after)} ids, {catalog.name} {len(before)}, "
                           "not the same in order")
    os.replace(output, catalog)
    return {**summary, "call_seconds": seconds, "ort_rows": session["rows"],
            "ort_runs": session["runs"], "ort_seconds": round(session["seconds"], 3)}


def rb_metrics(classifier, calls: dict[str, dict[str, Any] | None]) -> dict[str, float]:
    """The classifier's session settings and each scoring call's rows, session runs and
    seconds (:func:`_score_rb`'s summaries by call; ``None`` for a call not made), as the
    job's metrics (the module docstring names them)."""
    out = {f"rb_{k}": float(v) for k, v in classifier.settings.items()}
    scored = seconds = ort_seconds = rows = 0.0
    for name, summary in calls.items():
        if summary is None:
            continue
        out.update({f"rb_{name}_rows": float(summary["ort_rows"]),
                    f"rb_{name}_runs": float(summary["ort_runs"]),
                    f"rb_{name}_ort_s": summary["ort_seconds"],
                    f"rb_{name}_s": summary["call_seconds"]})
        scored += summary["scored"]
        seconds += summary["call_seconds"]
        ort_seconds += summary["ort_seconds"]
        rows += summary["ort_rows"]
    if scored:
        out["rb_score_ms"] = round(1000 * seconds / scored, 3)
    if rows:
        out["rb_ort_ms"] = round(1000 * ort_seconds / rows, 3)
    return out


def _run_naive(*, kit, work_dir, settings, seed, filename_bkg_subbed_science_image,
               gainmatched_reference, resampled_cov_map, nan_indices,
               reformatted_science_image, gain_times_exptime, thresh,
               science_err=None, flag_image: str | None = None) -> tuple[list[str], int]:
    """The naive subtraction, masked, and its SExtractor catalogs; no Photutils PSF-fit catalog is made.

    ``reformatted_science_image`` (the PSF-fit catalogs' sky coordinates) is
    taken with the other differencers' common arguments and not read.
    Returns its files, which the job keeps, and
    the catalog-outcome bits of the signs with no SExtractor catalog.
    """
    def w(name: str) -> Path:
        return work_dir / name

    filename_naive_diffimage = "naive_diffimage.fits"
    naive.compute_naive_difference_image(
        w(filename_bkg_subbed_science_image), w(gainmatched_reference), w(filename_naive_diffimage))

    masked = settings["naive_diffimage"]["naive_output_diffimage_file"]
    masking.mask_difference_image_with_resampled_reference_cov_map(
        w(filename_naive_diffimage), w(resampled_cov_map), w(masked), thresh)
    _restore_nans(w(masked), *nan_indices)

    masked_negative = masked.replace(".fits", "_negative.fits")
    scale_image_data(w(masked), -1.0, w(masked_negative))

    unc = masked.replace("masked.fits", "uncert_masked.fits")
    uncertainty.compute_diffimage_uncertainty(
        gain_times_exptime, w(filename_bkg_subbed_science_image), w(gainmatched_reference),
        w(resampled_cov_map), thresh, w(masked), w(unc), seed=seed, science_err_filename=science_err)

    counts = _sextractor_catalogs(
        kit=kit, work_dir=work_dir, settings=settings,
        positive={"detection": masked, "input": masked,
                  "catalog": masked.replace(".fits", ".txt")},
        negative={"detection": masked_negative, "input": masked_negative,
                  "catalog": masked_negative.replace(".fits", ".txt")},
        weight_image=unc, override_weight_type_and_filter=False,
        overrides=sextractor.detection_overrides(
            settings["sextractor_diffimage_naive"], False, settings["paths"]["cfg_path"]),
        flag_image=flag_image)
    catalogs = [name.replace(".fits", ".txt") for sign, name in (("positive", masked), ("negative", masked_negative))
                if counts[sign] is not None]
    return [masked, masked_negative, unc, *catalogs], _outcome_bits("naive", counts)
