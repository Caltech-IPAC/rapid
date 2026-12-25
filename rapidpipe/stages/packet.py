# ported-from: alerts/produce.py, alerts/providers.py, alerts/forced_phot.py @ 82bbca68
"""``packet``: one difference image's alert packets, schema 00.12, from named inputs.

Foundation plan v5, Part 2: a new port of `dev`'s ``alerts/`` package. It
runs as ``rapidpipe job local --stage packet`` under
:class:`rapidpipe.foundation.local.JobContext`: it reads what its job's
recorded inputs name in one short transaction, never the official views,
builds every packet in memory, writes the Avro container, its index and
the forced-photometry and catalog-match rows and returns; ``job local`` publishes.

Scope: ``{"expid", "sca", "fid"}``, the packet set's key without the
dataset (the run's). Recorded inputs at launch, every one an ``input`` row:

- ``sources``: exactly one, the epoch's source set, whose key is the
  packet set's key: the binding through which the set's xsources are
  official (rapid_docs ``decision-skip-sources``). Its xsources whose
  SExtractor ``flags`` equal ``[associate] xsource_flags`` and that the
  difference job made an xmember of an xobject are the triggers, cut to
  the ``[packet] max_alerts`` of highest |S/N| (shipped 2,000, `dev`'s
  per-chip cap; -1 keeps all). A trigger in several xobjects takes the
  lowest ``xaid`` (`dev`'s rule).
- ``psfs``: exactly one, the science-image PSF (key ``kind`` ``science``).
- ``catalogs``: the dataset's catalog copies, at most one per name among
  ``gaia``, ``ned`` and ``lvs``, each by its whole key (``dataset``, ``name``,
  ``version``; a key without ``dataset``, as runs before it named, reads too),
  its location the copy's prefix (rapid_docs ``decision-gaia-mirror``), opened
  by :func:`rapidpipe.science.catalogs.readers.catalog_reader`. Every catalog
  whose ``[packet] <name>_match`` is on must be named (the loop names them;
  a job that does not is refused); a named catalog is matched best-effort
  (rapid_docs ``decision-catalog-matches``).
- ``refimages``: exactly one, the reference whose mosaic catalog
  (``refimcatalogs`` cattype 1) gives the star and galaxy matches.

Read at execution, as the object catalog stands (the plan's amendment of
2026-10-24: best information at the time), and recorded exactly in the
manifest's ``reads``, of which the publisher writes to ``job_inputs`` the ones
no other row gives (:func:`rapidpipe.foundation.publish.recorded_reads`):

- the triggers' xobjects and their xmembers: every xmembership of those
  xobjects whose source set is official, and the set's own; ``sources``
  reads, one per source set read (a set's xsources are official through
  its ``sources`` binding);
- each of those sources' exposure: the official ``exposures`` row of its
  (dataset, expid), the one intake wrote, giving ``exposureTime``, the
  Roman observation identifiers (``program``, ``plan``, ``pass``,
  ``segment``, ``observation``, ``visit``, ``exposure``,
  ``observationId``) and, through ``surveys``, ``survey`` and
  ``programCategory`` (null when the program has no row, as `dev`'s
  ``survey``); ``exposures`` reads, one per exposure;
- the forced-photometry window: every difference image of the dataset
  whose difference is official, or the trigger's own, whose L2 ``mjdobs``
  is in ``[trigger - forced_window_days, trigger]`` and whose footprint
  holds one of the triggers' objects, whichever field the image is centred
  on (the field rule puts objects wherever a source falls, runbook part 12
  step 1), with its L2 row; ``diffimages`` and ``l2files`` reads;
- the official packet sets' ``forced`` rows measured on those images,
  reused, never re-measured; ``packets`` reads.

A late epoch's memberships therefore appear in packets issued after it
arrives, never in those already sent.

The packets are made from ``xsources``, ``xobjects`` and ``xmemberships``
only (rapid_docs ``decision-packets-from-xsources``; :data:`ALERT_CATALOG`),
each xsource read as a :class:`Source` by :func:`xsource_fields`. The
``sources``, ``objects`` and ``memberships`` tables are not read: the
``"sources"`` value of ``[packet] alert_catalog`` was retired with them
(Emily, 2026-11-11), and a run body that still names it is refused
(:func:`alert_catalog`). The index's ``aid`` and ``sid`` are the ``xaid``
and ``xsid``; a packet's ``diaSourceId``, the trigger's and every previous
detection's, is its xsource's set job and ``xsid`` packed into one ``long``
(:func:`~rapidpipe.science.alerts.param_registry.dia_source_id`), since the
``xsid`` alone repeats between sets.

The job's ``expects`` row names the previous packet binding for its key,
or none.

Per trigger, the packet (`dev`'s ``assemble_alert_for_source``):

- ``prvDiaSources``: the object's other members read, with ``trigger - prv_window_days <= mjdobs < trigger``: the
  trigger bound the plan adds (`dev` has no upper bound).
- ``diaObject``: ``ra0, dec0`` and ``raSigma, decSigma`` from the sums of
  the members read (:mod:`rapidpipe.science.statistics.sums`);
  ``nDiaSources`` is the count as of the trigger, the members with
  ``mjdobs <= trigger``, the trigger counted. The schema's doc string is
  `dev`'s ("Total number"), kept verbatim with the 00.07 files.
  ``nCoverage`` (``nDiaCoverage`` in 00.08 and 00.09, for 00.07's
  ``ncovhist`` stub; ZTF's ``ncovhist``) is the read's count of the
  dataset's official L2 files whose footprint holds the object's founding
  position, up to and including the trigger's image, the span
  ``nDiaSources`` counts (00.10; :data:`COVERAGE_SQL`,
  :func:`coverage_counts`): how often the position was observed against
  how often it was detected. The forced list stays the 30-day window.
- ``firstRefMjd``, ``lastRefMjd`` (not `dev`'s; rapid_docs
  decision-reference-dates): on every detection, the trigger and the
  previous ones, the earliest and latest ``mjdobs`` of the frames of the
  reference its own difference job named whose footprint holds the
  detection's position (:data:`REFERENCE_FRAMES_SQL`,
  :func:`reference_dates`); null where no frame does.
- ``prvDiaForcedSources``: `dev`'s forced photometry
  (:mod:`rapidpipe.science.alerts.forced`) at the object's founding
  position on every window image whose footprint holds it, both the
  difference image (with its PSF and uncertainty) and the background-
  subtracted science image (with that image's own science PSF, below; no
  uncertainty image is imported, so `dev`'s
  :func:`~rapidpipe.science.alerts.forced.error_array`
  fallback applies), merged one row per (object, image) as `dev`'s
  ``_run_forced`` merges them. An (object, image) pair whose
  ``forced_id`` an official packet set holds is copied from it. The difference
  image measured is the window's published one (SFFT since the
  differencer switch, with ``sfftdiffpsf.fits``, as `dev`'s ``diff_flavor =
  sfft``; ZOGY's ``diffpsf.fits`` for a window image published before it).
  Each window image's science PSF is the ``psfs`` row of its filter and
  SCA that its difference job named as an input, read from ``job_inputs``
  and recorded (:func:`science_psfs`); an image whose job named none (an
  import) takes the packet job's own named ``psfs`` input when the key
  matches, else the key's official row; an image with no row at all is
  measured on its difference image only, logged and counted in the
  summary's ``window_without_science_psf`` (`dev` 01f89299 skips the
  science product the same way; it takes the best ``psfs`` row per
  filter and SCA at the read, where this takes the row the image was
  differenced with).
- ``gaiaMatches``, ``nedMatches`` and ``lvsMatches``: each from the chip's
  cone of its copy, the footprint's centre and half-diagonal widened by the
  match radius and `dev`'s slack, and for Gaia by the largest proper motion
  over the epoch offset, with every Gaia row propagated from the mirror's
  ``ref_epoch`` to the trigger; within ``<name>_radius_arcsec``, at most
  ``<name>_max_matches``, NED's host selection under ``ned_host_selection``.
  A match that cannot run (the copy cannot be opened or cannot serve the
  cone, or the slice lacks a column) ships null for the set, the schema's
  "did not run", with the reason in the manifest's ``packet.catalogs.<name>``
  beside the release, the cone, the rows held and (Gaia) the leaves and row
  groups read; the set still issues. ``refStarMatches``/``refGalaxyMatches``
  from the reference mosaic catalog, likewise. ``ssMatches`` from `dev`'s
  KONA (:func:`_ss_matches`), under ``ss_match``, and null the same way when
  it cannot run.
- ``reliability`` from ``sources.rb`` or ``xsources.rb`` (the difference job's real/bogus
  score, SFFT only), and on a scored trigger ``reliabilityThreshold`` and
  ``reliabilityVersion`` from ``[packet] rb_threshold`` and ``rb_version``
  (:func:`reliability`); all three null on an unscored source.
- three cutouts, ``(2 stamp_half_width + 1)`` pixels square from the
  difference image, the background-subtracted science image and the
  resampled gain-matched reference beside it, off-chip pixels zero.
- the trigger's forced photometry on those three images at its ``x``,
  ``y`` (new, not `dev`'s; rapid_docs decision-trigger-forced-photometry,
  :func:`measure_triggers`): ``apFlux`` on the difference, ``scienceFlux``
  and ``scienceApFlux`` on the science image, ``refFlux`` and
  ``refApFlux`` on the reference (none when the run subtracts no
  background from it), with their errors and flags, each aperture
  ``[packet] aperture_diameter_px`` across and aperture-corrected from its
  image's PSF; measured on the trigger alone and stored nowhere, so null
  on every ``prvDiaSources`` entry.

A difference image's neighbours (its PSF, uncertainty, science image and
template) are read under the names its difference job published
(:func:`neighbour`, the job's manifest's ``difference.published.files``):
since round 4 the forced step's three inputs (the difference, its
uncertainty and the science image) plain and every other image gzipped,
before it every image gzipped; an imported difference, whose job records
no such list, has every neighbour under the difference's own suffix
(``.fits``, run 12's). The science image's error meshes
(:data:`~rapidpipe.science.alerts.forced.SCI_ERROR_BASENAME`) are read where
that list names them, so its error is computed at the positions alone,
and computed from the whole image (``Background2D``) where it does not: a
window may mix both, and the measurements are the same bit for bit. A
window image's files are
fetched when forced photometry reaches it, :data:`LOOKAHEAD` images ahead
of the one measured, into memory, decompressed there, and dropped once the
last image measured on them is done (:func:`measure_forced`), so a window
image writes nothing to the node's disk. A plain three-input file on S3 is
read in part (:func:`_stage_part`): its header, then only the rows within
:data:`PART_HALF_ROWS` of a position's row, the rest of the whole image's
grid NaN and so masked, which leaves every value the fit and the error
read the file's own (round 4 task 1: 1.452 s an image against 2.838 read
whole and gzipped, every ``forced.parquet`` equal byte for byte). The
trigger's three cutout images, their uncertainty images and PSFs
(:func:`trigger_files`) are fetched whole to disk by the read and kept. A
gzipped file on disk is
decompressed once (:func:`_plain`), to a plain file beside its staged copy,
or in the download cache for a ``file://`` product, which is never changed;
forced photometry and the cutouts then read the plain file, so the
trigger's difference and science images, read by both, and a science PSF
shared by several window images, are not decompressed again.

Outputs under the prefix: ``packets/<expid>-<sca>-<fid>.avro`` (one Avro
object container, deflate level 6, one record per block); the declared table
``packets`` (``packet_set.parquet``: the set's one row, naming the Avro file,
the index and the number of alerts, 0 for a set of none); and, kept only as
files, ``packet_index`` (``packets.parquet``, the index, one row per alert: its
trigger, its object and its record's block offset and length from
``fastavro.block_reader``; the send and the checks read it), ``external``
(``external.parquet``, the catalog matches, each row naming its catalog's job;
``catid`` is Gaia's ``source_id`` or NED's ``prefname``) and ``forced``
(``forced.parquet``, every row the packets carry, measured or reused, so the
set is self-contained), which is a table too under ``[packet]
forced_in_database``.
The manifest's ``metrics``: ``n_packets``, the set's packets, and
``n_packets_snr_gt20``, those whose source's fit flux over its error is
above 20 (``n_packets_bright_footprint`` was retired with the sources
path: an xsource's flags are the fit's, never that bit); and the job's seconds by
step, wall clock: ``packet_read_s``, the reads (:func:`_read`: the one
transaction and the trigger's files fetched);
``packet_forced_s``, the window's files fetched and the forced photometry
measured on them;
``packet_matching_s``, the catalog and reference-catalog matches;
``packet_cutouts_s``, the trigger's three images read and every stamp cut;
``packet_trigger_photometry_s``, the trigger photometry on those images;
``packet_calibration_s``, the fluxes converted to nJy and the pixel area
maps loaded;
``packet_assembly_s``, the packets built and written, the stamps' seconds
excluded. The last six are the ``packet`` summary's ``timing_s``, and its
``trigger_photometry`` records what was measured, the aperture's
diameter and each image's aperture correction.

The packets' fluxes are in nJy (new, not `dev`'s; rapid_docs
``decision-fluxes-in-njy``): each source and forced row, and the trigger
photometry (all three of its images on the science image's scale), is calibrated by
the zero point and the pixel area map of its own image's ``l2files`` row
(:func:`calibrate_fluxes`), each distinct map loaded once
(:func:`area_map_loader`), before assembly, so the object's flux statistics
are of calibrated fluxes. Each record carries its ``zeroPoint`` and
``pixelAreaFactor``. The ``forced`` table and the source tables keep
instrumental fluxes. A map is read from the pipeline's reference store
(:mod:`rapidpipe.science.references`) and never from CRDS; a set whose map
the store lacks is still issued, the fluxes on that map's images
calibrated by zero point alone. The summary's ``calibration`` records the
maps named, those the store lacked, how many fluxes had no zero point
(null), and under ``zero_point_only`` each such map with its images (by
``expid`` and ``sca``), the images that name no map under a null ``map``.

Under ``[packet] forced_in_database = false``, the shipped value, the set's
``forced.parquet`` is the only record of its forced photometry: the manifest
declares it as a file alone (:func:`packet_outputs`), so no row is loaded
into the database, and no stored row is reused (:func:`reuse_read`), so every
pair in the window is measured. The packets carry the same window either way.
"""

from __future__ import annotations

import dataclasses
import gzip
import io
import logging
import math
import os
import shutil
import time
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urlparse

import fastavro
import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
from astropy.time import Time
from psycopg2.extras import RealDictCursor

from rapidpipe.foundation.local import JobContext
from rapidpipe.foundation.prefix import cache_dir, get, is_staged, local_path
from rapidpipe.foundation.steps import add as add_count
from rapidpipe.foundation.steps import step, timed
from rapidpipe.products import storage
from rapidpipe.exitcodes import CommandExit, ExitCode
from rapidpipe.science import psfmodel, references
from rapidpipe.science.alerts import calibration
from rapidpipe.science.alerts import forced as fp
from rapidpipe.science.alerts.assemble import (
    VERSION, AlertContainer, assemble_alert, load_schema, sync_marker_for)
from rapidpipe.science.alerts.crossmatch import (
    GAIA_DEFAULT_REF_EPOCH, GAIA_PM_MAX_ARCSEC_PER_YEAR, NED_CONE_SLACK_ARCSEC, SS_CANDIDATE_SEP_ARCSEC,
    build_gaiacat, build_lvscat, build_nedcat, epoch_offset_years, load_refcat, match_gaiacat,
    match_lvscat, match_nedcat, match_refcat, match_ss_predictions, ss_candidate)
from rapidpipe.science.alerts.kona import (
    ephemeris_from_header, l2_primary_header, noon_jd, predict, use_kernels)
from rapidpipe.science.catalogs.readers import CATALOG_KINDS, catalog_reader, cone_of_corners
from rapidpipe.science.alerts.cutouts import CUTOUT_FILES, extract_stamp, load_fits_image
from rapidpipe.science.alerts.param_registry import midpoint_mjd
from rapidpipe.science.alerts.records import Cutouts, ForcedPhot, ObjectRecord, Source
from rapidpipe.science.difference.realbogus import version_of
from rapidpipe.science.spatial import field_neighbours, sky_cell, sky_cells
from rapidpipe.science.statistics.sums import Sums

logger = logging.getLogger(__name__)

#: `refimcatalogs.cattype` of the reference's mosaic SExtractor catalog.
REFCAT_CATTYPE = 1

#: `dev`'s upper edge of the forced window, so the trigger epoch is in it.
TRIGGER_EPSILON_DAYS = 1e-6

#: Slack on the window's reach for images a little larger than the trigger's (distortion).
WINDOW_REACH_MARGIN = 1.05

#: The ``packets`` row (schema.sql) of a set.
SET_SCHEMA = pa.schema([
    ("dataset", pa.string()), ("expid", pa.int32()), ("sca", pa.int16()), ("fid", pa.int16()),
    ("source_job", pa.int64()), ("trigger_mjd", pa.float64()), ("band", pa.string()),
    ("schema_version", pa.string()), ("npackets", pa.int32()),
    ("filename", pa.string()), ("index_filename", pa.string()),
])
#: The index file's columns, one row per alert.
INDEX_SCHEMA = pa.schema([
    ("dataset", pa.string()), ("expid", pa.int32()), ("sca", pa.int16()), ("fid", pa.int16()),
    ("object_job", pa.int64()), ("aid", pa.int64()), ("field", pa.int32()), ("source_job", pa.int64()),
    ("sid", pa.int64()), ("trigger_mjd", pa.float64()), ("band", pa.string()),
    ("schema_version", pa.string()), ("filename", pa.string()),
    ("byte_offset", pa.int64()), ("byte_length", pa.int64()),
])
FORCED_SCHEMA = pa.schema([
    ("forced_id", pa.int64()), ("aid", pa.int64()), ("field", pa.int32()), ("rid", pa.int32()),
    ("pid", pa.int32()),
    ("expid", pa.int32()), ("sca", pa.int16()), ("fid", pa.int16()), ("band", pa.string()),
    ("mjdobs", pa.float64()), ("ra", pa.float64()), ("dec", pa.float64()),
    ("x", pa.float32()), ("y", pa.float32()),
    ("psf_flux", pa.float64()), ("psf_fluxerr", pa.float64()),
    ("science_flux", pa.float64()), ("science_fluxerr", pa.float64()),
    ("flags", pa.int32()), ("time_proc", pa.float64()), ("mjdmid", pa.float64()),
])
EXTERNAL_SCHEMA = pa.schema([
    ("catid", pa.string()), ("ra", pa.float64()), ("dec", pa.float64()),
    ("sep", pa.float64()), ("pa", pa.float64()), ("source_job", pa.int64()),
    ("sid", pa.int64()), ("catalog_job", pa.int64()),
])

#: A row's band, and from its exposure the exposure time, the Roman observation identifiers and
#: the program's survey title and category, as `dev`'s provider selects them (``SOURCE_SELECT``;
#: the category is not `dev`'s).
EXPOSURE_COLUMNS = (
    ", f.filter AS band, e.job AS exposure_job, e.exptime,"
    " e.program_id, e.execution_plan, e.pass AS obs_pass, e.segment, e.observation, e.visit,"
    " e.exposure, e.observation_id, sv.program_title AS survey, sv.category AS program_category,"
    " lf.zptmag, lf.pixel_area_map, lf.mjdmid")
#: The exposure is the official ``exposures`` row of the source's (dataset, expid), the one intake
#: wrote; the survey is a LEFT JOIN, as `dev`'s, so a program not in ``surveys`` drops nothing.
#: The zero point and the pixel area map's name are those of the L2 row the source's difference
#: image was made from (rapid_docs ``decision-fluxes-in-njy``; not `dev`'s).
SOURCE_JOINS = (
    " JOIN filters f ON f.fid = s.fid"
    " LEFT JOIN official oe ON oe.closed_at IS NULL AND oe.product = 'exposures'"
    " AND oe.key = jsonb_build_object('dataset', s.dataset, 'expid', s.expid)"
    " LEFT JOIN exposures e ON e.job = oe.job AND e.dataset = s.dataset AND e.expid = s.expid"
    " LEFT JOIN surveys sv ON sv.program_id = e.program_id"
    " LEFT JOIN diffimages di ON di.job = s.job AND di.pid = s.pid"
    " LEFT JOIN l2files lf ON lf.rid = di.rid")

#: The reads of the tables divided by sky (schema.sql, "The pieces of the divided tables") each name
#: the sky cells they need as values, ``cells``, so PostgreSQL opens only those pieces. A read of many
#: keys probes the key's index once per key (``LATERAL`` with ``OFFSET 0``, which the planner cannot
#: flatten into a join): it keeps no statistics of a divided table as a whole, so a join's estimate
#: could choose to scan the pieces.

#: The trigger set's xmemberships, in the cells its job's row names: its xsources' xobjects and their
#: fields (``{aid}`` ``xaid``, ``{sid}`` ``xsid``; the templates are filled by :data:`ALERT_CATALOG`).
TRIGGER_SQL = ("SELECT {sid} AS sid, object_job, {aid} AS aid, field FROM {memberships}"
               " WHERE cell = ANY(%(cells)s::integer[]) AND job = %(own)s"
               " ORDER BY {sid}, {aid}, object_job")

#: The triggers' objects' founding positions, each looked up in its own cell.
ORIGINS_SQL = (
    "SELECT o.{aid} AS aid, o.ra0, o.dec0"
    " FROM unnest(%(object_cells)s::integer[], %(jobs)s::bigint[], %(aids)s::bigint[]) k (cell, job, aid)"
    " CROSS JOIN LATERAL (SELECT * FROM {objects} o WHERE o.cell = ANY(%(cells)s::integer[])"
    " AND o.cell = k.cell AND o.job = k.job AND o.{aid} = k.aid OFFSET 0) o")

#: The memberships of the triggers' objects whose source set is official, and the set's own, each
#: object's in its own cell (an object's memberships are filed under its field). An xmembership's
#: set is official through its ``sources`` binding, as its xsources are.
MEMBERSHIPS_SQL = (
    "SELECT m.{aid} AS aid, m.source_job, m.{sid} AS sid"
    " FROM unnest(%(object_cells)s::integer[], %(jobs)s::bigint[], %(aids)s::bigint[]) k (cell, job, aid)"
    " CROSS JOIN LATERAL (SELECT * FROM {memberships} m WHERE m.cell = ANY(%(cells)s::integer[])"
    " AND m.cell = k.cell AND m.object_job = k.job AND m.{aid} = k.aid OFFSET 0) m"
    " WHERE m.job = %(own)s OR EXISTS (SELECT 1 FROM official o WHERE o.closed_at IS NULL"
    " AND o.product = 'sources' AND o.job = m.job)")

#: Those members' source rows. A member is filed under its own field, which is its object's or one
#: beside it, since it lies within the match radius of the object: the cells are those fields'.
MEMBER_ROWS_SQL = (
    "SELECT {columns} FROM unnest(%(jobs)s::bigint[], %(sids)s::bigint[]) k (job, sid)"
    " CROSS JOIN LATERAL (SELECT * FROM {parent} s WHERE s.cell = ANY(%(cells)s::integer[])"
    " AND s.job = k.job AND s.{sid} = k.sid OFFSET 0) s" + SOURCE_JOINS)

#: The job's own source set's alertable rows, in the cells its job's row names.
OWN_ROWS_SQL = ("SELECT {columns} FROM {parent} s" + SOURCE_JOINS
                + " WHERE s.cell = ANY(%(cells)s::integer[]) AND s.job = %(own)s AND {alertable}"
                " ORDER BY s.{sid}")

#: An xsource row as it is read: the columns :func:`xsource_fields` maps to a :class:`Source`.
XSOURCE_COLUMNS = (
    "s.job AS source_job, s.dataset, s.xsid AS sid, s.expid, s.sca, s.mjdobs, s.ra, s.dec, s.x, s.y,"
    " s.fluxap1, s.fluxerrap1, s.fluxfit, s.snrfit, s.flagsfit, s.redchi, s.npixfit, s.cfit,"
    " s.sharpness, s.roundness1, s.roundness2, s.awinimage, s.bwinimage, s.field, s.hp6, s.hp9,"
    " s.pid, s.isdiffpos, s.rb, s.rblabel,"
    " s.errx2win, s.erry2win, s.errawinworld, s.errbwinworld, s.errthetawinworld,"
    " s.x2win, s.y2win, s.xywin" + EXPOSURE_COLUMNS)


@dataclasses.dataclass(frozen=True)
class AlertCatalog:
    """The tables a packet set is made from, and how their rows are read.

    ``alertable`` is the own set's trigger condition on the ``flags`` value.
    One instance, :data:`ALERT_CATALOG`: the sources path it
    was a choice against was retired with the ``sources`` table.
    """
    parent: str
    objects: str
    memberships: str
    aid: str
    sid: str
    columns: str
    alertable: str

    def sql(self, template: str) -> str:
        """``template`` with this catalog's tables and columns."""
        return template.format(parent=self.parent, objects=self.objects, memberships=self.memberships,
                               aid=self.aid, sid=self.sid, columns=self.columns,
                               alertable=self.alertable)


#: The tables the packets are made from (rapid_docs decision-packets-from-xsources): the xsources,
#: xobjects and xmemberships; an xsource triggers when its SExtractor flags equal the value given.
ALERT_CATALOG = AlertCatalog("xsources", "xobjects", "xmemberships", "xaid", "xsid", XSOURCE_COLUMNS,
                             "s.flags = %(flags)s")

#: The one value ``[packet] alert_catalog`` may hold, kept only so a stored run body that names
#: the retired ``"sources"`` path is refused by name rather than read against a dropped table.
RETIRED_ALERT_CATALOG = "sources"


def alert_catalog(settings: dict) -> str:
    """The run's alert catalog, always ``"xsources"``; a body naming ``"sources"`` is refused.

    Parameters
    ----------
    settings : dict
        The run's settings body. A body without the key, stored before
        it, reads the xsources like every other.

    Returns
    -------
    str
        ``"xsources"``.

    Raises
    ------
    ValueError
        When the body names ``"sources"`` (the path retired with the
        table, Emily, 2026-11-11) or anything but ``"xsources"``.
    """
    name = settings["packet"].get("alert_catalog", ALERT_CATALOG.parent)
    if name == RETIRED_ALERT_CATALOG:
        raise ValueError("[packet] alert_catalog = \"sources\" was retired with the sources table:"
                         " packets are made from the xsources only, and this run body cannot be replayed")
    if name != ALERT_CATALOG.parent:
        raise ValueError(f"[packet] alert_catalog must be {ALERT_CATALOG.parent!r}, got {name!r}")
    return name


def _finite(value) -> float | None:
    """``value`` as a float, or None when it is null or not finite."""
    if value is None:
        return None
    value = float(value)
    return value if math.isfinite(value) else None


def _root(variance) -> float | None:
    """The square root of ``variance``, or None when it is null, not finite or negative."""
    variance = _finite(variance)
    return math.sqrt(variance) if variance is not None and variance >= 0 else None


def sky_errors(a, b, theta) -> tuple[float | None, float | None]:
    """A position's 1-sigma uncertainties along right ascension and declination.

    Parameters
    ----------
    a, b : float or None
        The error ellipse's axes, ``ERRAWIN_WORLD`` and ``ERRBWIN_WORLD`` [deg].
    theta : float or None
        Its angle from the right ascension axis, ``ERRTHETAWIN_WORLD`` [deg].

    Returns
    -------
    tuple
        ``sqrt(a² cos²θ + b² sin²θ)`` and ``sqrt(a² sin²θ + b² cos²θ)`` [deg],
        each an angle on the sky (the first is the uncertainty in
        ``ra × cos(dec)``, rapid_docs decision-position-uncertainties);
        both None when a value is null or not finite or an axis is negative.
    """
    a, b, theta = _finite(a), _finite(b), _finite(theta)
    if a is None or b is None or theta is None or a < 0 or b < 0:
        return None, None
    cos, sin = math.cos(math.radians(theta)), math.sin(math.radians(theta))
    return math.hypot(a * cos, b * sin), math.hypot(a * sin, b * cos)


def xsource_fields(row: dict) -> dict:
    """An xsource row (:data:`XSOURCE_COLUMNS`) as :class:`Source` fields, the ruling's mapping.

    The PSF fit of `dev`'s extra columns gives ``fluxfit``, ``fluxerr``
    (``fluxfit / snrfit``) and ``flags`` (``flagsfit``); an xsource not
    fitted (``fluxfit`` or ``snrfit`` null or not finite, or ``snrfit``
    0) has all three null: psfFlux is never the aperture's (00.10; 00.09
    sent ``FLUX_APER_1`` and ``FLUXERR_APER_1`` with flags 0, Emily,
    2026-12-08). ``xapflux``, ``xapfluxerr`` are always the 3 px
    aperture, kept to rank a trigger with no fit and not sent (``apflux``
    is the trigger's forced aperture, :func:`measure_triggers`);
    ``x``, ``y`` are ``XWIN_IMAGE``, ``YWIN_IMAGE`` made zero-based, the
    position ``ra``, ``dec`` give. The PSF fit's centroid is not read: the
    database's ``xsources`` has none, only the set's ``xsources.parquet``
    (todo item 7: the alert's position once the fits are bounded).
    ``elongation`` is ``AWIN_IMAGE / BWIN_IMAGE`` (new, not `dev`'s), null
    without both widths. ``xerr``, ``yerr`` are the square roots of
    ``ERRX2WIN_IMAGE``, ``ERRY2WIN_IMAGE`` and ``raerr``, ``decerr`` are
    :func:`sky_errors` of the position's error ellipse (new, not `dev`'s),
    null for a row stored before the columns were. ``ixx``, ``iyy``,
    ``ixy`` are ``X2WIN_IMAGE``, ``Y2WIN_IMAGE``, ``XYWIN_IMAGE`` as stored,
    in pixel^2 (new, not `dev`'s), null likewise.

    Parameters
    ----------
    row : dict
        One xsource row with its exposure's columns, as read.

    Returns
    -------
    dict
        The row's :class:`Source` fields, the exposure's columns unchanged.
    """
    out = dict(row)
    x, y = out.pop("x"), out.pop("y")
    fluxap, fluxerrap = _finite(out.pop("fluxap1")), _finite(out.pop("fluxerrap1"))
    fluxfit, snrfit = _finite(out.pop("fluxfit")), _finite(out.pop("snrfit"))
    flagsfit = out.pop("flagsfit")
    awin, bwin = _finite(out.pop("awinimage")), _finite(out.pop("bwinimage"))
    fitted = fluxfit is not None and snrfit                # snrfit neither null nor 0
    xerr, yerr = _root(out.pop("errx2win")), _root(out.pop("erry2win"))
    raerr, decerr = sky_errors(out.pop("errawinworld"), out.pop("errbwinworld"),
                               out.pop("errthetawinworld"))
    out.update(xerr=xerr, yerr=yerr, raerr=raerr, decerr=decerr)
    # TODO: evaluate arcsec^2 on the sky's axes (rapid_docs decision-second-moments)
    out.update(ixx=_finite(out.pop("x2win")), iyy=_finite(out.pop("y2win")), ixy=_finite(out.pop("xywin")))
    out.update(x=float(x) - 1.0, y=float(y) - 1.0,
               xapflux=fluxap, xapfluxerr=fluxerrap,
               fluxfit=fluxfit if fitted else None,
               fluxerr=fluxfit / snrfit if fitted else None,
               flags=int(flagsfit or 0) if fitted else None,
               elongation=awin / bwin if awin is not None and bwin is not None and bwin > 0 else None)
    return out


#: The window's candidate difference images: official, or the trigger's own, of the dataset, by L2
#: mjdobs, centred within ``reach`` degrees of the trigger image's centre (two of its half-diagonals,
#: so every image that can overlap it); :func:`_read` keeps those whose footprint holds an object.
WINDOW_SQL = (
    "SELECT d.job, d.pid, d.rid, d.dataset, d.expid, d.sca, d.fid, d.filename,"
    " d.ra1, d.dec1, d.ra2, d.dec2, d.ra3, d.dec3, d.ra4, d.dec4, f.filter,"
    " l.mjdobs, l.exptime, l.mjdmid, l.job AS l2_job, l.filename AS l2file, l.zptmag, l.pixel_area_map,"
    " j.manifest #> '{difference,published,files}' AS published"
    " FROM diffimages d JOIN filters f ON f.fid = d.fid JOIN l2files l ON l.rid = d.rid"
    " JOIN jobs j ON j.id = d.job"
    " WHERE d.dataset = %(dataset)s"
    " AND 2 * asin(sqrt(power(sin(radians(d.dec0 - %(dec0)s) / 2), 2) + cos(radians(d.dec0))"
    " * cos(radians(%(dec0)s)) * power(sin(radians(d.ra0 - %(ra0)s) / 2), 2))) <= radians(%(reach)s)"
    " AND l.mjdobs BETWEEN %(lo)s AND %(hi)s"
    " AND (d.job = %(own)s OR EXISTS (SELECT 1 FROM official o WHERE o.closed_at IS NULL"
    " AND o.product = 'diffimages' AND o.job = d.job))"
    " ORDER BY l.mjdobs, d.expid, d.sca, d.fid")

#: The dataset's official L2 files that may hold the triggers' objects, up to and including the
#: trigger's image (ZTF's ``ncovhist``, the alert's ``nCoverage``, over the span ``nDiaSources``
#: counts: Emily, 2026-12-08): those listing an object's field among the fields they overlap, by
#: the GIN index; :func:`coverage` counts those whose footprint holds each object. The L2 record,
#: not the difference images: whether the sky was observed there, not whether the pipeline
#: differenced it.
COVERAGE_SQL = (
    "SELECT l.ra1, l.dec1, l.ra2, l.dec2, l.ra3, l.dec3, l.ra4, l.dec4 FROM l2files l"
    " WHERE l.dataset = %(dataset)s AND l.mjdobs <= %(hi)s"
    " AND (l.overlapfields && %(fields)s::integer[] OR l.field = ANY(%(fields)s::integer[]))"
    " AND EXISTS (SELECT 1 FROM official o WHERE o.closed_at IS NULL"
    " AND o.product = 'l2files' AND o.job = l.job)")

#: The reference each difference job named as its input, by that job: one row per job, since an
#: object's history spans many jobs that share a few references.
JOB_REFERENCES_SQL = (
    "SELECT i.job, r.job AS ref_job, r.rfid, r.dataset, r.field, r.fid FROM job_inputs i"
    " JOIN refimages r ON r.job = i.source_job AND r.dataset = i.key ->> 'dataset'"
    " AND r.field = (i.key ->> 'field')::integer AND r.fid = (i.key ->> 'fid')::smallint"
    " WHERE i.job = ANY(%s) AND i.kind = 'input' AND i.product = 'refimages'")

#: The frames coadded into the given references, each reference's once: each frame's start and
#: corners (``firstRefMjd``, ``lastRefMjd``; :func:`reference_dates`).
REFERENCE_FRAMES_SQL = (
    "SELECT m.job AS ref_job, m.rfid, l.mjdobs, l.mjdmid, l.exptime,"
    " l.ra1, l.dec1, l.ra2, l.dec2, l.ra3, l.dec3, l.ra4, l.dec4 FROM refimimages m"
    " JOIN l2files l ON l.rid = m.rid"
    " WHERE (m.job, m.rfid) IN (SELECT * FROM unnest(%s::bigint[], %s::integer[]))")

#: The columns of a reused forced row: its set's job, then the row as ``forced.parquet`` holds it.
REUSE_COLUMNS = ("job", *FORCED_SCHEMA.names)

#: Official packet sets' forced rows of the triggers' objects on the window's images, in the
#: objects' cells (a forced row is filed under its object's field), each with its set's
#: job, in no order (:func:`reuse_rows` chooses among copies). Only these rows can be reused: a
#: pair's ``forced_id`` hashes its object. Run 277's job 160585 read every object's rows on its
#: images, 3.8 M of which 19,650 were reused, and died at 5,120 MiB (packet-window-lean).
#: The ``(aid, pid)`` index is probed once per distinct object (``LATERAL`` with
#: ``OFFSET 0``, so the probe cannot be flattened into a join), because ``aid`` is a position hash and
#: every earlier run and dataset of the same stars has rows of the same objects there: as
#: ``aid = ANY(...)`` the planner overestimated the matches about 6.4-fold and chose a parallel scan
#: (run 306, reuse-read-plan). With ``pid`` in the index the probe passes over the index entries of
#: the object's other rows and visits the heap only for the window's.
#: The columns are named, not the whole row, and there is no ``ORDER BY``: a sort of whole-row
#: values by ``ctid`` spilled about 166 MB to temporary files a call in run 313, where the read
#: was 24 % of the database's time (db-load).
REUSE_SQL = ("SELECT " + ", ".join(f"r.{c}" for c in REUSE_COLUMNS)
             + " FROM (SELECT DISTINCT unnest(%(aids)s::bigint[]) AS aid) a CROSS JOIN LATERAL"
             " (SELECT " + ", ".join(f"f.{c}" for c in REUSE_COLUMNS) + " FROM forced f"
             " WHERE f.cell = ANY(%(cells)s::integer[]) AND f.aid = a.aid AND f.pid = ANY(%(pids)s::integer[]) OFFSET 0) r"
             " WHERE EXISTS (SELECT 1 FROM official o WHERE o.closed_at IS NULL"
             " AND o.product = 'packets' AND o.job = r.job)")

#: The official packet sets holding any forced row on the window's images in the given fields,
#: with their keys: the ``packets`` reads the manifest records, one row per set, in one
#: statement. A set holds a row on an image only if that image was in its window, and a packet job
#: records a ``diffimages`` read of every image of its window, so the sets that can hold one are
#: those with such a read of one of these images' jobs (``job_inputs``, by ``source_job``); each
#: of those that is official is then asked for one row on these images through the
#: ``(job, forced_id)`` index, the search ending at the first. The read this replaces joined every
#: forced row on those images to its set, with no index on ``pid`` (run 289: 129 GB read, 62
#: sessions in it at once, the read step 5 s to 2,000 s; publish-throughput).
REUSE_SETS_SQL = ("WITH sharing AS MATERIALIZED (SELECT DISTINCT i.job FROM job_inputs i"
                  " WHERE i.source_job = ANY(%(image_jobs)s::bigint[])"
                  " AND i.kind = 'input' AND i.product = 'diffimages'),"
                  " sets AS MATERIALIZED (SELECT DISTINCT o.job, o.key ->> 'dataset' AS p_dataset,"
                  " (o.key ->> 'expid')::integer AS p_expid,"
                  " (o.key ->> 'sca')::smallint AS p_sca, (o.key ->> 'fid')::smallint AS p_fid"
                  " FROM sharing s JOIN official o"
                  " ON o.closed_at IS NULL AND o.product = 'packets' AND o.job = s.job)"
                  " SELECT s.* FROM sets s CROSS JOIN LATERAL"
                  " (SELECT 1 FROM forced f WHERE f.cell = ANY(%(cells)s::integer[]) AND f.job = s.job"
                  " AND f.field = ANY(%(fields)s::integer[]) AND f.pid = ANY(%(pids)s::integer[]) LIMIT 1) held")

#: Window images whose files are fetched ahead of the one being measured (``measure_forced``), each
#: by its own fetch thread. 1 was the smallest within 5 % of the fastest at 0, 1, 2 and 4 on run 277's
#: job 160585 (83 window images; packet-window-lean), while the science image's error array made the
#: measuring the slower side. Once that error was computed only about the positions (rapid 689) the
#: fetch was the slower side: on run 298's job 234033 replayed on one CPU, its first 150 window images'
#: forced step took 635 s at 1 and 479 s at 2, the rows byte-equal (forced-step-profile). Each image
#: staged is about 200 MiB decompressed.
LOOKAHEAD = 2


@dataclasses.dataclass
class WindowImage:
    """One named difference image of the window, with the URLs of the files measured on it.

    The files are fetched when the image is measured (:func:`measure_forced`), not when it is read.
    """

    pid: int
    rid: int
    expid: int
    sca: int
    fid: int
    band: str
    mjdobs: float
    corners: tuple[float, ...]
    diff: str
    diff_psf: str
    diff_uncert: str | None
    sci: str
    sci_psf: str | None                           # None: no psfs row for the image; science not measured
    l2: str | None = None                         # the L2 file's URL: the trigger's header holds the ephemeris
    exptime: float | None = None                  # the L2 row's EXPTIME
    mjdmid: float | None = None                   # the L2 row's mid-time; None: stored before the column

    @property
    def midpoint(self) -> float:
        """The image's mid-time: stored, else the start plus half the exposure time."""
        return midpoint_mjd(self.mjdobs, self.exptime, self.mjdmid)
    zptmag: float | None = None                   # the L2 row's AB zero point: its forced fluxes in nJy
    pixel_area_map: str | None = None             # the L2 row's pixel area map, by its CRDS name
    sci_error: str | None = None                  # the science image's error meshes; None: Background2D here
    published: frozenset[str] | None = None       # the names its difference job published (neighbour)


@dataclasses.dataclass
class CatalogInput:
    """A named ``catalogs`` input: the row's job and the cone reader over its location.

    ``reader`` is None, with ``error`` saying why, when the copy could not
    be opened: the match then does not run and its field ships null.
    """
    name: str
    job: int
    reader: Any = None
    error: str | None = None


def _open_catalog(name: str, job: int, location: str) -> CatalogInput:
    """The reader over a catalog's location, or the reason it could not be opened."""
    try:
        return CatalogInput(name, job, catalog_reader(name, location))
    except Exception as exc:  # noqa: BLE001 - any failure to open: the match does not run
        logger.warning("%s catalog at %s could not be opened (%s: %s); %s matching not run",
                       name, location, type(exc).__name__, exc, name)
        return CatalogInput(name, job, None, f"{type(exc).__name__}: {exc}")


@dataclasses.dataclass
class Read:
    """Everything the job reads, as plain values."""

    key: dict
    source_job: int
    object_job: dict[int, int]                   # aid -> the object's founding job
    field_of: dict[int, int]                     # aid -> the object's field
    flags_zero: int                              # the set's sources with no rejecting flag
    triggers: list[Source]                       # those that are members of an object
    aid_of: dict[int, int]                       # trigger sid -> aid
    objects: dict[int, tuple[float, float, Sums]]
    members: dict[int, list[tuple[int, Source]]]  # aid -> (source set, member)
    images: list[WindowImage]
    trigger_image: WindowImage
    reuse: dict[int, dict]                       # forced_id -> predecessor row
    coverage: dict[int, int]                     # aid -> official L2 files whose footprint holds it
    catalogs: dict[str, CatalogInput]            # by name, the ones the job names
    refcat_path: Path | None
    reads: list[dict] = dataclasses.field(default_factory=list)  # what was read at execution
    capped: int = 0                              # triggers dropped by [packet] max_alerts
    revision: str = ""                           # runs.revision of the job's run


def forced_in_database(packet: dict) -> bool:
    """``[packet] forced_in_database``; true when absent, as in a body stored before the key."""
    return bool(packet.get("forced_in_database", True))


def reuse_read(cur, packet: dict, fields: list[int], aids: list[int], pids: list[int],
               image_jobs: list[int]) -> tuple[dict[int, dict], dict[int, dict]]:
    """:func:`reuse_rows`, or nothing read when the forced rows are not in the database."""
    if not forced_in_database(packet):
        return {}, {}
    return reuse_rows(cur, fields, aids, pids, image_jobs)


def packet_outputs(packet: dict) -> list[tuple]:
    """The manifest's declared outputs: the set's row, and the products kept only as files, ``forced``
    among them unless its rows are loaded into the database (:func:`forced_in_database`)."""
    return [("packets", "packet_set.parquet"), ("packet_index", "packets.parquet", False),
            ("forced", "forced.parquet") if forced_in_database(packet) else ("forced", "forced.parquet", False),
            ("external", "external.parquet", False)]


def cap_triggers(triggers: list[Source], max_alerts: int) -> tuple[list[Source], int]:
    """`dev`'s ``_cut_to_max_sources``: the ``max_alerts`` triggers of highest |S/N|, in their
    order, and how many were dropped; -1 keeps every trigger (`dev`'s 0), 0 keeps none.

    `dev` ranks by signed S/N with a missing one last; here the absolute
    value, so a negative source (``isdiffpos`` false, once the source set
    carries them) ranks by its strength. A trigger without a PSF fit ranks
    by its stored SExtractor aperture S/N (``xapflux``), as it did when
    00.09 sent the aperture as its psfFlux; a missing S/N still ranks last.
    The cap comes before the trigger photometry, so only kept triggers are
    measured.
    """
    if max_alerts < 0 or len(triggers) <= max_alerts:
        return triggers, 0

    def snr(s: Source) -> float | None:
        if s.snr is not None:
            return s.snr
        return s.xapflux / s.xapfluxerr if s.xapflux is not None and s.xapfluxerr else None

    ranked = sorted(triggers, key=lambda s: (snr(s) is None, -abs(snr(s) or 0.0)))
    kept = {s.sid for s in ranked[:max_alerts]}
    return [s for s in triggers if s.sid in kept], len(triggers) - max_alerts


def _one(inputs: list[dict], product: str, job: int) -> dict:
    rows = [i for i in inputs if i["product"] == product]
    if len(rows) != 1:
        raise ValueError(f"job {job}: {len(rows)} {product} inputs; exactly one")
    return rows[0]


def _key_where(key: dict, alias: str) -> tuple[str, list]:
    names = sorted(key)
    return " AND ".join(f"{alias}.{n} = %s" for n in names), [key[n] for n in names]


def _member_rows(cur, object_jobs: list[int], aids: list[int], own: int,
                 fields: list[int], catalog: AlertCatalog = ALERT_CATALOG) -> list[dict]:
    """The xmembers of the triggers' xobjects, each with its xobject's ``member_aid``.

    The xmemberships first (:data:`MEMBERSHIPS_SQL`), then the members' own rows
    (:data:`MEMBER_ROWS_SQL`). A member appears once per
    xobject, ordered by xobject, source set and xsource id.

    Parameters
    ----------
    cur : psycopg2 cursor
        The reading transaction's ``RealDictCursor``.
    object_jobs, aids : list of int
        The triggers' objects, as (founding job, object id) pairs.
    own : int
        The job's own source set, whose memberships count before it is official.
    fields : list of int
        Each object's field, in their order.
    catalog : AlertCatalog, optional
        The tables read (:data:`ALERT_CATALOG`).

    Returns
    -------
    list of dict
        One row per (object, member) with the catalog's columns and ``member_aid``.
    """
    cur.execute(catalog.sql(MEMBERSHIPS_SQL),
                {"jobs": object_jobs, "aids": aids, "own": own, "cells": sky_cells(fields),
                 "object_cells": [sky_cell(f) for f in fields]})
    links = {(r["aid"], r["source_job"], r["sid"]) for r in cur.fetchall()}
    keys = sorted({(job, sid) for _, job, sid in links})
    around = set(fields).union(*(field_neighbours(f) for f in set(fields)))
    cur.execute(catalog.sql(MEMBER_ROWS_SQL), {"jobs": [k[0] for k in keys], "sids": [k[1] for k in keys],
                                               "cells": sky_cells(around)})
    found = {(row["source_job"], row["sid"]): dict(row) for row in cur.fetchall()}
    return [{"member_aid": aid, **found[(job, sid)]}
            for aid, job, sid in sorted(links) if (job, sid) in found]


def _read(job: JobContext) -> Read:
    """Everything the job reads, its inputs and the catalog as it stands, in one short transaction."""
    inputs = [i for i in job.inputs if i["kind"] == "input"]
    sources_in = _one(inputs, "sources", job.job)
    key = dict(sources_in["key"])
    if {k: key.get(k) for k in ("expid", "sca", "fid")} != {
            k: job.scope[k] for k in ("expid", "sca", "fid")}:
        raise ValueError(f"job {job.job}: the sources input {key} is not the scope's key {job.scope}")
    source_job = sources_in["source_job"]
    psf_in = _one(inputs, "psfs", job.job)
    catalog_ins = [i for i in inputs if i["product"] == "catalogs"]
    names = [i["key"].get("name") for i in catalog_ins]
    if len(set(names)) != len(names) or not set(names) <= set(CATALOG_KINDS):
        raise ValueError(f"job {job.job}: catalogs inputs named {names}; at most one of each of {CATALOG_KINDS}")
    # A switch the run's body lacks is off (the body predates that catalog), as the loop reads it.
    switched_on = [n for n in CATALOG_KINDS if job.settings["packet"].get(f"{n}_match", False)]
    if not set(switched_on) <= set(names):
        raise ValueError(f"job {job.job}: [packet] switches on {switched_on} but the job names {names}")
    ref_in = _one(inputs, "refimages", job.job)
    window_days = float(job.settings["packet"]["forced_window_days"])
    max_alerts = job.settings["packet"]["max_alerts"]
    alert_catalog(job.settings)                  # refuses a body naming the retired sources path
    catalog = ALERT_CATALOG
    alertable_flags = int(job.settings["associate"]["xsource_flags"])

    def as_source(row):
        return Source.from_row(xsource_fields(row))

    if not isinstance(max_alerts, int) or isinstance(max_alerts, bool) or max_alerts < -1:
        raise ValueError(f"[packet] max_alerts must be an integer, -1 for no cap, got {max_alerts!r}")
    reads: list[dict] = []

    with job.connect() as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute("SELECT cells FROM jobs WHERE id = %s", (source_job,))
        own_set = {"own": source_job, "cells": cur.fetchone()["cells"], "flags": alertable_flags}
        cur.execute(catalog.sql(OWN_ROWS_SQL), own_set)
        rows = cur.fetchall()
        alertable = [as_source(r) for r in rows]
        exposures = {(r["dataset"], r["expid"]): r["exposure_job"] for r in rows}

        cur.execute(catalog.sql(TRIGGER_SQL), own_set)
        aid_of, object_job, field_of = {}, {}, {}
        for r in cur.fetchall():                 # ordered by aid: the lowest is first
            if r["sid"] not in aid_of:
                aid_of[r["sid"]] = r["aid"]
                object_job[r["aid"]] = r["object_job"]
                field_of[r["aid"]] = r["field"]
        triggers = [s for s in alertable if s.sid in aid_of]
        triggers, capped = cap_triggers(triggers, max_alerts)
        if capped:
            logger.info("job %s: keeping the %d highest-|S/N| of %d triggers; %d dropped"
                        " ([packet] max_alerts, dev's temporary stand-in for a real/bogus cut)",
                        job.job, len(triggers), len(triggers) + capped, capped)
        aids = sorted({aid_of[s.sid] for s in triggers})
        fields = sorted({field_of[a] for a in aids})
        cur.execute(catalog.sql(ORIGINS_SQL), {
            "cells": sky_cells(fields), "object_cells": [sky_cell(field_of[a]) for a in aids],
            "jobs": [object_job[a] for a in aids], "aids": aids})
        origin = {r["aid"]: (r["ra0"], r["dec0"]) for r in cur.fetchall()}
        # The triggers share one image, so one cut serves them all: nDiaSources' span (history()).
        trigger_mjd = max((s.mjdobs for s in triggers), default=0.0)
        cur.execute(COVERAGE_SQL, {"dataset": key["dataset"], "fields": fields,
                                   "hi": trigger_mjd + TRIGGER_EPSILON_DAYS})
        coverage = dict(zip(aids, coverage_counts(cur.fetchall(), [origin[a] for a in aids])))

        members: dict[int, list[tuple[int, Source]]] = {}
        objects: dict[int, tuple[float, float, Sums]] = {
            aid: (*origin[aid], Sums(*origin[aid])) for aid in aids}
        member_sets = set()
        for row in _member_rows(cur, [object_job[a] for a in aids], aids, source_job,
                                [field_of[a] for a in aids], catalog):
            aid = row.pop("member_aid")
            member = as_source(row)
            member.aid = aid
            members.setdefault(aid, []).append((row["source_job"], member))
            # the packet reads only the position statistics; an unfitted member has no PSF flux
            objects[aid][2].add(member.ra, member.dec, 0.0 if member.fluxfit is None else member.fluxfit)
            member_sets.add(row["source_job"])
            exposures[row["dataset"], row["expid"]] = row["exposure_job"]
        reads += [{"product": "exposures", "key": {"dataset": d, "expid": e}, "source_job": j}
                  for (d, e), j in sorted(exposures.items()) if j is not None]
        if member_sets:
            cur.execute("SELECT DISTINCT job, dataset, expid, sca, fid FROM diffimages"
                        " WHERE job = ANY(%s) ORDER BY job", (sorted(member_sets),))
            reads += [{"product": "sources", "source_job": r.pop("job"), "key": dict(r)}
                      for r in cur.fetchall()]
        by_set: dict[int, list[Source]] = {source_job: list(triggers)}
        for set_job, member in (pair for pairs in members.values() for pair in pairs):
            by_set.setdefault(set_job, []).append(member)
        reads += set_reference_dates(cur, by_set, ref_in)

        cur.execute("SELECT filename FROM psfs WHERE job = %s AND "
                    + _key_where(psf_in["key"], "psfs")[0],
                    (psf_in["source_job"], *_key_where(psf_in["key"], "psfs")[1]))
        named_psf = cur.fetchone()
        if named_psf is None:
            raise ValueError(f"job {job.job}: no psfs row {psf_in['key']} in job {psf_in['source_job']}")
        named_psf = {"job": psf_in["source_job"], "key": dict(psf_in["key"]),
                     "filename": named_psf["filename"]}

        cur.execute("SELECT d.ra0, d.dec0, d.ra1, d.dec1, d.ra2, d.dec2, d.ra3, d.dec3, d.ra4, d.dec4,"
                    " l.mjdobs FROM diffimages d JOIN l2files l ON l.rid = d.rid"
                    " WHERE d.job = %s", (source_job,))
        own = cur.fetchone()
        if own is None:
            raise ValueError(f"job {job.job}: source set {source_job} has no difference image row")
        cur.execute(WINDOW_SQL, {"dataset": key["dataset"], "ra0": own["ra0"], "dec0": own["dec0"],
                                 "reach": window_reach(own), "own": source_job,
                                 "lo": own["mjdobs"] - window_days,
                                 "hi": own["mjdobs"] + TRIGGER_EPSILON_DAYS})
        images = []
        chosen = covering(cur.fetchall(), [objects[a][:2] for a in aids], source_job)
        psf_rows, psf_reads = science_psfs(cur, chosen, key["dataset"], named_psf)
        reads += psf_reads
        fetched_psfs: dict[str, str] = {}
        oversampled = psfmodel.fit_model(job.settings) == "oversampled"
        for d in chosen:
            image_key = {"dataset": d["dataset"], "expid": d["expid"], "sca": d["sca"], "fid": d["fid"]}
            reads += [{"product": "diffimages", "key": image_key, "source_job": d["job"]},
                      {"product": "l2files", "key": image_key, "source_job": d["l2_job"]}]
            psf_row = psf_rows.get(d["job"])
            if psf_row is None:
                logger.warning("job %s: window image pid=%s (expid %s sca %s fid %s) has no science"
                               " psfs row; measured on its difference image only",
                               job.job, d["pid"], d["expid"], d["sca"], d["fid"])
                sci_psf = None
            elif oversampled:                    # fetched now: a missing stamp rejects the job
                if psf_row["filename"] not in fetched_psfs:
                    fetched_psfs[psf_row["filename"]] = _fit_psf(job, psf_row["filename"]).as_uri()
                sci_psf = fetched_psfs[psf_row["filename"]]
            else:
                sci_psf = psf_row["filename"]
            diff = d["filename"]
            plain = diff.rsplit("/", 1)[-1].removesuffix(".gz")
            uncert = fp.DIFF_UNCERT_BASENAMES.get(plain)
            published = None if d.get("published") is None else frozenset(d["published"])
            images.append(WindowImage(
                pid=d["pid"], rid=d["rid"], expid=d["expid"], sca=d["sca"], fid=d["fid"],
                band=d["filter"], mjdobs=d["mjdobs"],
                corners=tuple(d[c] for c in ("ra1", "dec1", "ra2", "dec2",
                                             "ra3", "dec3", "ra4", "dec4")),
                # Under [psf] fit_model = "oversampled" the difference is fitted with the science
                # PSF's oversampled stamp too: without cross-convolution, which the setting
                # requires, SFFT's difference PSF is the science PSF.
                diff=diff, diff_psf=(sci_psf if oversampled and sci_psf is not None
                                     else _beside_url(diff, fp.DIFF_PSF_BASENAMES[plain], published)),
                diff_uncert=_beside_url(diff, uncert, published) if uncert else None,
                sci=_beside_url(diff, fp.SCI_BASENAME, published), sci_psf=sci_psf, l2=d["l2file"],
                sci_error=(_beside_url(diff, fp.SCI_ERROR_BASENAME, published)
                           if published is not None and fp.SCI_ERROR_BASENAME in published else None),
                published=published,
                exptime=d["exptime"], mjdmid=d["mjdmid"], zptmag=d["zptmag"],
                pixel_area_map=d["pixel_area_map"]))
            if (d["expid"], d["sca"], d["fid"]) == (key["expid"], key["sca"], key["fid"]):
                # the cutouts' three images and what the trigger photometry measures them with,
                # fetched now and kept
                for url in trigger_files(images[-1]).urls():
                    get(url)

        reuse, reused_sets = reuse_read(cur, job.settings["packet"], fields, aids,
                                        [i.pid for i in images], sorted({d["job"] for d in chosen}))
        reads += [{"product": "packets", "key": k, "source_job": j}
                  for j, k in sorted(reused_sets.items())]

        locations: dict[str, tuple[int, str]] = {}
        for cat_in in catalog_ins:
            where, values = _key_where(cat_in["key"], "c")
            cur.execute("SELECT c.location FROM catalogs c WHERE c.job = %s AND " + where,
                        (cat_in["source_job"], *values))
            row = cur.fetchone()
            if row is None:
                raise ValueError(f"job {job.job}: no catalogs row {cat_in['key']} in job {cat_in['source_job']}")
            locations[cat_in["key"]["name"]] = (cat_in["source_job"], row["location"])
        cur.execute("SELECT c.filename FROM refimcatalogs c JOIN refimages r"
                    " ON r.job = c.job AND r.rfid = c.rfid"
                    " WHERE c.job = %s AND c.cattype = %s AND "
                    + _key_where(ref_in["key"], "r")[0] + " ORDER BY c.rfcatid DESC LIMIT 1",
                    (ref_in["source_job"], REFCAT_CATTYPE, *_key_where(ref_in["key"], "r")[1]))
        ref = cur.fetchone()
        cur.execute("SELECT revision FROM runs WHERE id = %s", (job.run,))
        revision = cur.fetchone()["revision"]     # NOT NULL; run create refuses an empty one
        conn.rollback()
    if ref is None:  # the reference stage always writes its catalog's row
        raise ValueError(f"job {job.job}: reference {ref_in['key']} of job {ref_in['source_job']}"
                         " has no refimcatalogs row")

    trigger_image = [i for i in images if (i.expid, i.sca, i.fid) == (key["expid"], key["sca"], key["fid"])]
    if len(trigger_image) != 1:
        raise ValueError(f"job {job.job}: the trigger's difference image is not in its window")
    return Read(key=key, source_job=source_job, object_job=object_job,
                field_of=field_of,
                flags_zero=len(alertable), triggers=triggers, capped=capped,
                aid_of=aid_of, objects=objects, members=members, images=images,
                trigger_image=trigger_image[0], reuse=reuse, coverage=coverage,
                catalogs={name: _open_catalog(name, catalog_job, location)
                          for name, (catalog_job, location) in locations.items()},
                refcat_path=get(ref["filename"]), reads=reads, revision=revision)


def reuse_rows(cur, fields: list[int], aids: list[int], pids: list[int],
               image_jobs: list[int]) -> tuple[dict[int, dict], dict[int, dict]]:
    """The forced rows the job can reuse, by ``forced_id``, and the packet sets to record as read.

    The rows are the official packet sets' rows of the objects ``aids`` on the images ``pids``
    (:data:`REUSE_SQL`), each held once, as a plain dict without its set's job. The sets, by job
    with their keys, are every official set holding a row on those images in the objects'
    fields (:data:`REUSE_SETS_SQL`), the ``packets`` reads the stage has always recorded.
    A ``forced_id`` several sets hold (every set that carried the pair holds a copy) takes the
    copy of the latest ``time_proc``, then of the highest set job: the copies differ only in
    their own ``time_proc`` (run 313, db-load), so the choice decides only a reused row's
    ``time_proc``, its ``prvDiaForcedSources`` entry's ``timeProcessedMjd``, and it does not
    depend on where the rows lie in the table.

    Parameters
    ----------
    cur : psycopg2 cursor
        The reading transaction's ``RealDictCursor``.
    fields : list of int
        The objects' fields.
    aids, pids : list of int
        The triggers' objects and the window's difference images.
    image_jobs : list of int
        The difference jobs of the window's images, the jobs a packet set's ``diffimages``
        reads name.
    """
    reuse: dict[int, dict] = {}
    sets: dict[int, dict] = {}
    if not fields or not aids or not pids:
        return reuse, sets
    params = {"aids": aids, "pids": pids, "image_jobs": image_jobs, "fields": fields,
              "cells": sky_cells(fields)}
    cur.execute(REUSE_SETS_SQL, params)
    for row in cur.fetchall():
        sets[row["job"]] = {"dataset": row["p_dataset"], "expid": row["p_expid"],
                            "sca": row["p_sca"], "fid": row["p_fid"]}
    rank: dict[int, tuple[float, int]] = {}      # forced_id -> its chosen copy's (time_proc, job)
    cur.execute(REUSE_SQL, params)
    for row in cur:                              # one row object at a time, never a list of them
        order = (row["time_proc"], row.pop("job"))
        held = rank.get(row["forced_id"])
        if held is None or order > held:
            rank[row["forced_id"]] = order
            reuse[row["forced_id"]] = dict(row)
    return reuse, sets


#: The science ``psfs`` rows the window images' difference jobs named as inputs, by image job.
IMAGE_PSFS_SQL = (
    "SELECT i.job, p.job AS psf_job, p.fid, p.sca, p.filename FROM job_inputs i"
    " JOIN psfs p ON p.job = i.source_job AND p.kind = 'science'"
    " AND p.dataset = i.key ->> 'dataset' AND p.fid = (i.key ->> 'fid')::smallint"
    " AND p.sca = (i.key ->> 'sca')::smallint"
    " WHERE i.job = ANY(%s) AND i.kind = 'input' AND i.product = 'psfs'"
    " AND i.key ->> 'kind' = 'science'")

#: The official science ``psfs`` rows of a dataset for the given (fid, sca) pairs.
OFFICIAL_PSFS_SQL = (
    "SELECT job AS psf_job, fid, sca, filename FROM psfs_official"
    " WHERE dataset = %s AND kind = 'science' AND (fid, sca) IN"
    " (SELECT * FROM unnest(%s::smallint[], %s::smallint[]))")


def science_psfs(cur, images: list[dict], dataset: str,
                 named: dict) -> tuple[dict[int, dict | None], list[dict]]:
    """Each window image's science PSF row, by the image's job, and the reads to record.

    An image's PSF is, in order: the science ``psfs`` row its difference
    job named as an input (what the image was differenced with); the
    packet job's own named ``psfs`` input ``named`` (``job``, ``key``,
    ``filename``) when its filter and SCA are the image's; the official
    row for the image's filter and SCA at the read; or None. Every row
    read that is not ``named`` (already among the job's inputs) is
    returned as a ``psfs`` read, once.
    """
    jobs = sorted({d["job"] for d in images})
    found: dict[int, dict] = {}
    if jobs:
        cur.execute(IMAGE_PSFS_SQL, (jobs,))
        for row in cur.fetchall():
            found[row["job"]] = {"psf_job": row["psf_job"], "fid": row["fid"], "sca": row["sca"],
                                 "filename": row["filename"]}
    named_pair = (int(named["key"]["fid"]), int(named["key"]["sca"]))
    pending = sorted({(d["fid"], d["sca"]) for d in images
                      if d["job"] not in found and (d["fid"], d["sca"]) != named_pair})
    official: dict[tuple[int, int], dict] = {}
    if pending:
        cur.execute(OFFICIAL_PSFS_SQL, (dataset, [f for f, _ in pending], [s for _, s in pending]))
        for row in cur.fetchall():
            official[row["fid"], row["sca"]] = {"psf_job": row["psf_job"], "fid": row["fid"],
                                                "sca": row["sca"], "filename": row["filename"]}
    rows: dict[int, dict | None] = {}
    for d in images:
        if d["job"] in found:
            rows[d["job"]] = found[d["job"]]
        elif (d["fid"], d["sca"]) == named_pair:
            rows[d["job"]] = {"psf_job": named["job"], "fid": d["fid"], "sca": d["sca"],
                              "filename": named["filename"]}
        else:
            rows[d["job"]] = official.get((d["fid"], d["sca"]))
    reads = []
    for row in sorted({(r["psf_job"], r["fid"], r["sca"]) for r in rows.values() if r}):
        psf_job, fid, sca = row
        if psf_job == named["job"] and (fid, sca) == named_pair:
            continue
        reads.append({"product": "psfs", "key": {"dataset": dataset, "fid": fid, "sca": sca,
                                                 "kind": "science"}, "source_job": psf_job})
    return rows, reads


def window_reach(image: dict) -> float:
    """Degrees from ``image``'s centre within which another image's centre may put it in the window.

    Two of its centre-to-corner separations, with :data:`WINDOW_REACH_MARGIN`:
    an image of the same detector overlapping it is centred within that.
    """
    return 2 * max(_separation(image["ra0"], image["dec0"], image[f"ra{n}"], image[f"dec{n}"])
                   for n in range(1, 5)) * WINDOW_REACH_MARGIN


def covering(candidates: list[dict], positions: list[tuple[float, float]], own: int) -> list[dict]:
    """The candidate window images whose footprint holds one of ``positions``, and the trigger's own (job ``own``)."""
    corners = np.array([[d[c] for c in ("ra1", "dec1", "ra2", "dec2", "ra3", "dec3", "ra4", "dec4")]
                        for d in candidates], dtype=float).reshape(-1, 8)
    holds = (fp.contains_positions(corners, [p[0] for p in positions], [p[1] for p in positions])
             if positions and len(candidates) else np.zeros((len(candidates), 0), dtype=bool))
    return [d for d, row in zip(candidates, holds) if d["job"] == own or row.any()]


def coverage_counts(candidates: list[dict], positions: list[tuple[float, float]],
                    chunk: int = 4096) -> list[int]:
    """How many of ``candidates`` (rows with the eight corner columns) hold each of ``positions``.

    The footprint test is :func:`covering`'s, exact on the sphere, run
    ``chunk`` images at a time so a long history (GBTDS: tens of
    thousands of L2 files over a field) never holds one images-by-objects
    matrix at once.
    """
    counts = np.zeros(len(positions), dtype=int)
    if not positions:
        return []
    ra, dec = [p[0] for p in positions], [p[1] for p in positions]
    for start in range(0, len(candidates), chunk):
        corners = np.array([[d[c] for c in ("ra1", "dec1", "ra2", "dec2", "ra3", "dec3", "ra4", "dec4")]
                            for d in candidates[start:start + chunk]], dtype=float).reshape(-1, 8)
        counts += fp.contains_positions(corners, ra, dec).sum(axis=0)
    return [int(n) for n in counts]


def reference_dates(frames: list[dict],
                    positions: list[tuple[float, float]]) -> list[tuple[float | None, float | None]]:
    """The earliest and latest midpoint of the ``frames`` whose footprint holds each of ``positions``.

    ``frames`` are one reference's coadded L2 rows (``mjdobs``, ``mjdmid``,
    ``exptime`` and the eight corner columns); each frame's time is its
    :func:`midpoint_mjd`, as every alert time is (00.10; the start before).
    The footprint test is :func:`covering`'s. A position no frame holds
    gives ``(None, None)``.
    """
    if not positions:
        return []
    if not frames:
        return [(None, None)] * len(positions)
    corners = np.array([[f[c] for c in ("ra1", "dec1", "ra2", "dec2", "ra3", "dec3", "ra4", "dec4")]
                        for f in frames], dtype=float).reshape(-1, 8)
    holds = fp.contains_positions(corners, [p[0] for p in positions], [p[1] for p in positions])
    mids = np.array([midpoint_mjd(f["mjdobs"], f.get("exptime"), f.get("mjdmid")) for f in frames],
                    dtype=float)
    dates = []
    for held in (mids[column] for column in holds.T):
        dates.append((float(held.min()), float(held.max())) if held.size else (None, None))
    return dates


def set_reference_dates(cur, by_set: dict[int, list[Source]], named: dict) -> list[dict]:
    """Set ``first_ref_mjd`` and ``last_ref_mjd`` on each source, and return the reads to record.

    ``by_set`` holds the sources by their source set's job, the difference
    job: each takes the reference that job named as its input
    (:data:`JOB_REFERENCES_SQL`), at its own position. The sets are grouped
    by reference: each distinct reference's frames are read once
    (:data:`REFERENCE_FRAMES_SQL`) and all the sources made against it are
    tested together. A set whose job named no reference (an imported
    epoch) leaves its sources' dates None. Every reference read that is
    not ``named``, the packet job's own ``refimages`` input, is returned
    as a ``refimages`` read, once.
    """
    made_against: dict[tuple[int, int], list[Source]] = {}       # (ref_job, rfid) -> its sources
    keys: dict[int, dict] = {}
    if by_set:
        cur.execute(JOB_REFERENCES_SQL, (sorted(by_set),))
        for row in cur.fetchall():
            made_against.setdefault((row["ref_job"], row["rfid"]), []).extend(by_set[row["job"]])
            keys[row["ref_job"]] = {"dataset": row["dataset"], "field": row["field"], "fid": row["fid"]}
    frames: dict[tuple[int, int], list[dict]] = {}
    if made_against:
        references = sorted(made_against)
        cur.execute(REFERENCE_FRAMES_SQL, ([r[0] for r in references], [r[1] for r in references]))
        for row in cur.fetchall():
            frames.setdefault((row["ref_job"], row["rfid"]), []).append(row)
    for reference, sources in made_against.items():
        dates = reference_dates(frames.get(reference, []), [(s.ra, s.dec) for s in sources])
        for source, (first, last) in zip(sources, dates):
            source.first_ref_mjd, source.last_ref_mjd = first, last
    return [{"product": "refimages", "key": key, "source_job": ref_job}
            for ref_job, key in sorted(keys.items()) if ref_job != named["source_job"]]


def _separation(ra1: float, dec1: float, ra2: float, dec2: float) -> float:
    """Degrees between two positions, the haversine the window's query evaluates."""
    r1, d1, r2, d2 = map(math.radians, (ra1, dec1, ra2, dec2))
    h = math.sin((d2 - d1) / 2) ** 2 + math.cos(d1) * math.cos(d2) * math.sin((r2 - r1) / 2) ** 2
    return math.degrees(2 * math.asin(math.sqrt(min(1.0, h))))


def neighbour(name: str, diff: str, published: frozenset[str] | None = None) -> str:
    """The published name of the difference image ``diff``'s neighbour ``name`` (its plain name):
    as its difference job ``published`` it, plain or gzipped, where the job records that list;
    otherwise gzipped beside a gzipped image (an import publishes every file plain)."""
    if published is not None:
        return name if name in published else name + ".gz"
    return name + ".gz" if diff.endswith(".fits.gz") else name


def _fit_psf(job: JobContext, science_psf_url: str) -> Path:
    """The oversampled stamp the import keeps beside the science PSF ``science_psf_url``
    (``[psf] fit_model = "oversampled"``); a missing one rejects the job (exit 65)."""
    name = psfmodel.companion_name(science_psf_url)
    try:
        return get(science_psf_url.rsplit("/", 1)[0] + "/" + name)
    except FileNotFoundError:
        raise CommandExit(int(ExitCode.INPUT_REJECTED),
                          f"job {job.job}: [psf] fit_model = \"oversampled\" but no {name} beside the "
                          f"science PSF {science_psf_url}") from None


def _beside_url(url: str, name: str, published: frozenset[str] | None = None) -> str:
    """The URL of the neighbour ``name`` of the difference image ``url``, in its directory."""
    return url.rsplit("/", 1)[0] + "/" + neighbour(name, url, published)


def _beside(url: str, name: str) -> Path:
    """The neighbour ``name`` of the difference image ``url``, in its directory, fetched like it."""
    return get(_beside_url(url, name))


def _local(url: str) -> Path:
    """Where :func:`~rapidpipe.foundation.prefix.get` puts ``url``'s file, fetched or not."""
    parsed = urlparse(url)
    if parsed.scheme == "file":
        return local_path(url)
    return cache_dir() / parsed.netloc / parsed.path.lstrip("/")


def _stage(url: str, client) -> tuple[Path | bytes, int]:
    """``url``'s file readable, and the bytes downloaded for it: a file already on disk (a
    ``file://`` product, or one the read fetched and keeps, the cutouts' images) as its plain
    file (:func:`_plain`), any other fetched into memory and decompressed there, as bytes.

    In memory, because a full packet node's staged files held its root disk at its write limit
    and their removal cost 0.5 s an image (round 3's division, rapid PR 765); the bytes are the
    file's, so what is read from them is the same.

    ``get`` without its step: this runs in a fetch thread, which must not enter a step
    (:mod:`rapidpipe.foundation.steps`); the measuring thread charges its wait to ``s3_read``.
    The thread's seconds are counted as ``forced_fetch_download_s`` and ``forced_fetch_gunzip_s``
    (the latter whether or not there was anything to decompress), summed over the threads.
    """
    path = _local(url)
    parsed = urlparse(url)
    if parsed.scheme == "file" or path.is_file() or (path.suffix == ".gz" and path.with_suffix("").is_file()):
        with timed("forced_fetch_gunzip_s"):
            return _plain(path), 0
    buffer = io.BytesIO()
    try:
        with timed("forced_fetch_download_s"):
            client.download_fileobj(parsed.netloc, parsed.path.lstrip("/"), buffer)
    except Exception as exc:  # noqa: BLE001 - ClientError-shaped, as get
        if storage.is_not_found(exc):
            raise FileNotFoundError(url) from exc
        raise
    fetched = buffer.getbuffer().nbytes
    with timed("forced_fetch_gunzip_s"), buffer.getbuffer() as raw:
        data = gzip.decompress(raw) if path.suffix == ".gz" else bytes(raw)
    return data, fetched


#: Rows read either side of a position's row in a read in part (:func:`_stage_part`): the fit's
#: 7 px box and its 4 px aperture's bounding box reach 5; one more.
PART_HALF_ROWS = 6
#: Bands closer than this many rows are fetched as one request.
PART_GAP_ROWS = 32
#: The first request's bytes: a header of up to eight FITS blocks.
PART_HEAD_BYTES = 8 * 2880
#: Requests in flight for one file.
PART_THREADS = 8
#: A header card that ends a FITS header.
_END_CARD = b"END" + b" " * 77


def _get_range(client, bucket: str, key: str, start: int, stop: int) -> bytes:
    """Bytes ``[start, stop)`` of ``s3://bucket/key``, one request."""
    return client.get_object(Bucket=bucket, Key=key, Range=f"bytes={start}-{stop - 1}")["Body"].read()


def _header_end(head: bytes) -> int | None:
    """The index of the ``END`` card among ``head``'s 80-byte cards, or None before it."""
    for i in range(0, len(head) - 79, 80):
        if head[i:i + 80] == _END_CARD:
            return i // 80
    return None


def _stage_part(url: str, todo: list[fp.Position], client) -> tuple[tuple | Path | bytes, int]:
    """``url``'s plain FITS image on S3 read in part, and the bytes downloaded for it: its header,
    then only the rows within :data:`PART_HALF_ROWS` of a position of ``todo`` on the chip (by the
    file's own WCS), as ``(data, header)``; every other pixel NaN, so masked. ``data`` is float64 on
    the whole image's grid and its read pixels are the file's exactly, so the fit and the error are
    the whole image's, bit for bit (round 4 task 1). A file whose primary HDU is not an unscaled
    float32 image is read whole (:func:`_stage`).

    Runs in a fetch thread, as :func:`_stage`; the thread's seconds are counted as
    ``forced_fetch_download_s``, ``forced_fetch_part_plan_s`` (the header, the WCS and the bands)
    and ``forced_fetch_part_fill_s``, and the requests, rows and files as ``forced_fetch_requests``,
    ``forced_fetch_part_rows`` and ``forced_fetch_part_files``.
    """
    from astropy.io import fits as _fits
    from astropy.wcs import WCS

    parsed = urlparse(url)
    bucket, key = parsed.netloc, parsed.path.lstrip("/")
    requests = 0
    try:
        with timed("forced_fetch_download_s"):
            head = _get_range(client, bucket, key, 0, PART_HEAD_BYTES)
            requests += 1
            while (end := _header_end(head)) is None:
                more = _get_range(client, bucket, key, len(head), len(head) + PART_HEAD_BYTES)
                requests += 1
                if not more:
                    raise ValueError(f"{url}: no END card in its header")
                head += more
    except Exception as exc:  # noqa: BLE001 - ClientError-shaped, as _stage
        if storage.is_not_found(exc):
            raise FileNotFoundError(url) from exc
        raise
    with timed("forced_fetch_part_plan_s"):
        offset = -(-(end + 1) * 80 // 2880) * 2880
        header = _fits.Header.fromstring(head[:offset].decode("ascii"))
        plain = (header.get("BITPIX") == -32 and header.get("NAXIS") == 2
                 and "BSCALE" not in header and "BZERO" not in header)
        if plain:
            nx, ny = int(header["NAXIS1"]), int(header["NAXIS2"])
            _, y, on_chip = fp.project_positions(WCS(header), (ny, nx), todo)
            bands = []
            for j in np.unique(np.rint(y[on_chip] - 1.0).astype(int)):
                lo, hi = max(0, j - PART_HALF_ROWS), min(ny, j + PART_HALF_ROWS + 1)
                if bands and lo <= bands[-1][1] + PART_GAP_ROWS:
                    bands[-1][1] = max(bands[-1][1], hi)
                else:
                    bands.append([lo, hi])
    add_count("forced_fetch_requests", requests)
    if not plain:
        data, fetched = _stage(url, client)
        add_count("forced_fetch_requests", 1)
        return data, fetched + len(head)
    row_bytes = nx * 4
    with timed("forced_fetch_download_s"):
        with ThreadPoolExecutor(max_workers=PART_THREADS) as pool:
            parts = list(pool.map(lambda b: _get_range(client, bucket, key, offset + b[0] * row_bytes,
                                                       offset + b[1] * row_bytes), bands))
    with timed("forced_fetch_part_fill_s"):
        data = np.full((ny, nx), np.nan)
        for (lo, hi), raw in zip(bands, parts):
            data[lo:hi] = np.frombuffer(raw, dtype=">f4").reshape(hi - lo, nx)
    add_count("forced_fetch_requests", len(bands))
    add_count("forced_fetch_part_rows", int(sum(hi - lo for lo, hi in bands)))
    add_count("forced_fetch_part_files", 1)
    return (data, header), len(head) + sum(len(p) for p in parts)


def _read_in_part(url: str, image: WindowImage, keep: frozenset[str]) -> bool:
    """Whether ``image``'s file ``url`` is read in part (:func:`_stage_part`): one of the forced
    step's three inputs, plain, on S3, and not a cutout image the read keeps whole."""
    return (url in (image.diff, image.diff_uncert, image.sci) and url not in keep
            and urlparse(url).scheme == "s3" and not url.endswith(".gz"))


def _plain(path: Path) -> Path:
    """``path``, or for a ``.gz`` its plain file, decompressed on the first read: beside a staged
    download, which is then removed, or for a ``file://`` URL's own file, a published product
    left as it is, in the download cache."""
    if path.suffix != ".gz":
        return path
    staged = is_staged(path)
    plain = (path if staged else cache_dir() / "plain" / path.relative_to(path.anchor)).with_suffix("")
    if not plain.exists():
        plain.parent.mkdir(parents=True, exist_ok=True)
        with gzip.open(path, "rb") as src, plain.open("wb") as dst:
            shutil.copyfileobj(src, dst)
        if staged:
            path.unlink()
    return plain


def cutout_files(diff: str, published: frozenset[str] | None = None) -> list[str]:
    """The URLs of the cutouts' difference, science and reference images beside the trigger's
    difference image ``diff`` (its job's ``published`` names, :func:`neighbour`): fetched by
    :func:`_read` and kept for the cutouts."""
    return [diff, *(_beside_url(diff, CUTOUT_FILES[k], published) for k in ("sci", "ref"))]


#: The gain-matched reference's uncertainty image beside the difference image, the template
#: cutout's (``CUTOUT_FILES["ref"]``) uncertainty: the difference stage's resampled reference
#: uncertainty scaled by ``scalefacref``.
REF_UNCERT_NAME = "awaicgen_output_mosaic_uncert_image_resampled_gainmatched.fits"

#: The reference PSF the differencers got, beside the difference image (the difference stage's
#: ``REFERENCE_PSF_NAME``; a stage module imports no other stage).
REF_PSF_NAME = "refimage_psf.fits"


@dataclasses.dataclass(frozen=True)
class TriggerFiles:
    """The URLs the trigger photometry measures on (:func:`measure_triggers`).

    Each is beside the trigger's difference image but ``sci_psf``, its
    psfs row's file, None when it has none (no science PSF fit, the
    science aperture corrected by ``diff_psf``).
    """
    diff: str
    diff_uncert: str
    diff_psf: str
    sci: str
    sci_uncert: str
    sci_psf: str | None
    ref: str
    ref_uncert: str
    ref_psf: str

    def urls(self) -> list[str]:
        """Every URL, each once."""
        return list(dict.fromkeys(u for u in dataclasses.astuple(self) if u is not None))


def trigger_files(image: WindowImage) -> TriggerFiles:
    """The trigger image's :class:`TriggerFiles`.

    The science image's uncertainty is named after its L2 file, as the
    difference stage names it (``<L2 name>_reformatted_unc.fits``).
    """
    if image.diff_uncert is None or image.l2 is None:
        raise ValueError(f"the trigger's difference image {image.diff} has no "
                         f"{'uncertainty image' if image.l2 else 'L2 file'} to measure with")
    diff, sci, ref = cutout_files(image.diff, image.published)
    l2_name = image.l2.rsplit("/", 1)[-1].removesuffix(".gz")
    return TriggerFiles(diff=diff, diff_uncert=image.diff_uncert, diff_psf=image.diff_psf,
                        sci=sci, sci_uncert=_beside_url(image.diff, l2_name.replace(".fits", "_reformatted_unc.fits"),
                                                                 image.published),
                        sci_psf=image.sci_psf,
                        ref=ref, ref_uncert=_beside_url(image.diff, REF_UNCERT_NAME, image.published),
                        ref_psf=_beside_url(image.diff, REF_PSF_NAME, image.published))


def _files(image: WindowImage) -> list[str]:
    """The URLs of the files ``image`` is measured on, each once."""
    urls = [image.diff, image.diff_psf, image.diff_uncert]
    if image.sci_psf is not None:
        urls += [image.sci, image.sci_psf, image.sci_error]
    return list(dict.fromkeys(u for u in urls if u is not None))


def measure_forced(images: list[WindowImage], positions: list[fp.Position],
                   reuse: dict[int, dict], time_proc: float, keep: frozenset[str] = frozenset(),
                   lookahead: int = LOOKAHEAD, min_light: float = 0.0) -> tuple[list[dict], int]:
    """One forced row per (object, image) whose footprint holds the object.

    A pair whose ``forced_id`` is in ``reuse`` is that row, unchanged; the
    rest are measured on both images of the epoch and merged as `dev`'s
    ``_run_forced`` merges them (``x``, ``y`` from the difference image,
    ``flags`` the OR of both fits'). A position the footprint test admits
    but the pixel margin rejects gets no row, as in `dev`. Returns the rows
    and how many were measured.

    An image with a pair to measure has its files fetched while the
    ``lookahead`` images before it are measured, in fetch threads, into memory
    (:func:`_stage`; the three inputs of a plain image on S3 in part, :func:`_stage_part`, and
    its science error from its meshes file where it has one), and each is dropped once the last
    image measured on it is
    done, so the job holds about ``lookahead + 1`` images' files whatever its
    window (run 277: 813 jobs filled the node's disk holding the whole window). A
    file shared by several images (a science PSF) is fetched once and
    dropped after the last of them; a file already on disk is read there, and
    the files in ``keep`` (the trigger's cutout images) and a ``file://``
    product's own file are never removed.
    An image whose pairs are all reused is not fetched. ``min_light`` is
    ``[packet] forced_min_psf_light``, for
    :func:`~rapidpipe.science.alerts.forced.psfphot`.

    Its seconds are counted beside the steps (:func:`~rapidpipe.foundation.steps.timed`), so a
    window image's cost can be divided: ``forced_elapsed_s``, this call's wall seconds;
    ``forced_fetch_wait_s``, the measuring thread's wait on the fetch threads (inside
    ``step_s3_read_s``); ``forced_remove_s``, dropping or removing staged files; ``forced_images``, the images
    measured; the fetch threads' ``forced_fetch_*`` (:func:`_stage`, :func:`_stage_part`) and the measuring's
    ``forced_read_*``, ``forced_convert_*``, ``forced_mask_s``, ``forced_wcs_s``,
    ``forced_project_s``, ``forced_error_*``, ``forced_psf_s`` and ``forced_fit_s``
    (:func:`~rapidpipe.science.alerts.forced.forced_photometry`).
    """
    if not positions or not images:
        return [], 0
    with timed("forced_elapsed_s"):
        return _measure_window(images, positions, reuse, time_proc, keep, lookahead, min_light)


def _measure_window(images: list[WindowImage], positions: list[fp.Position],
                    reuse: dict[int, dict], time_proc: float, keep: frozenset[str],
                    lookahead: int, min_light: float) -> tuple[list[dict], int]:
    """:func:`measure_forced`'s work, timed by it."""
    holds = fp.contains_positions(np.array([i.corners for i in images]),
                                  [p.ra for p in positions], [p.dec for p in positions])
    plan = []                                    # (image, reused rows, positions to measure)
    for image, row_mask in zip(images, holds):
        reused, todo = [], []
        for p in (positions[j] for j in np.flatnonzero(row_mask)):
            forced_id = fp.forced_measurement_id(image.rid, p.pos_id, p.ra, p.dec)
            if forced_id in reuse:
                row = dict(reuse[forced_id])
                if row.get("mjdmid") is None:    # measured before the column: its image's
                    row["mjdmid"] = image.midpoint
                reused.append(row)
            else:
                todo.append(p)
        plan.append((image, reused, todo))
    queue = [_files(image) for image, _, todo in plan if todo]
    measured_plan = [(image, todo) for image, _, todo in plan if todo]
    users = Counter(url for urls in queue for url in urls)
    client = (storage.s3_client() if any(urlparse(u).scheme == "s3" for u in users) else None)
    pool = ThreadPoolExecutor(max_workers=max(1, lookahead), thread_name_prefix="packet-fetch")
    staged = {}                                  # url -> the future of its (file, bytes fetched)
    counted: set[str] = set()                    # urls whose bytes are in s3_read_bytes
    submitted = done = 0
    rows: list[dict] = []
    measured = 0
    try:
        for image, reused, todo in plan:
            rows.extend(reused)
            if not todo:
                continue
            while submitted < len(queue) and submitted <= done + lookahead:
                for url in queue[submitted]:
                    if url not in staged:
                        ahead, ahead_todo = measured_plan[submitted]
                        if _read_in_part(url, ahead, keep):
                            staged[url] = pool.submit(_stage_part, url, ahead_todo, client)
                        else:
                            staged[url] = pool.submit(_stage, url, client)
                submitted += 1
            local = {}
            with step("s3_read"), timed("forced_fetch_wait_s"):   # the wait for the fetch threads
                for url in queue[done]:
                    local[url], fetched = staged[url].result()
                    if url not in counted:
                        counted.add(url)
                        add_count("s3_read_bytes", fetched)
            new_rows = _measure_image(image, todo, local, time_proc, min_light)
            rows.extend(new_rows)
            measured += len(new_rows)
            with timed("forced_remove_s"):
                for url in queue[done]:
                    users[url] -= 1
                    if users[url]:
                        continue
                    del staged[url]                  # its bytes, if in memory, are dropped
                    if isinstance(local[url], Path) and url not in keep and is_staged(local[url]):
                        local[url].unlink(missing_ok=True)
            add_count("forced_images", 1)
            done += 1
    finally:
        pool.shutdown(wait=True, cancel_futures=True)
    return rows, measured


def _readable(file):
    """What :func:`~rapidpipe.science.alerts.forced.forced_photometry` opens for a staged file: its
    path or its bytes as a file (:func:`_stage`), or a read in part's ``(data, header)``
    (:func:`_stage_part`) as it is."""
    if isinstance(file, tuple):
        return file
    return str(file) if isinstance(file, Path) else io.BytesIO(file)


def _measure_image(image: WindowImage, todo: list[fp.Position], local: dict[str, Path | bytes],
                   time_proc: float, min_light: float = 0.0) -> list[dict]:
    """The rows of ``todo`` measured on ``image``, its files staged at ``local`` (URL to a path,
    the file's bytes, :func:`_stage`, or its pixels and header read in part, :func:`_stage_part`)."""
    merged: dict[int, dict] = {}
    for product, path, psf, uncert in (("diff", image.diff, image.diff_psf, image.diff_uncert),
                                       ("science", image.sci, image.sci_psf, None)):
        if psf is None:                          # no science PSF: the difference alone, as dev
            continue
        meshes = image.sci_error if product == "science" else None
        for m in fp.forced_photometry(_readable(local[path]), _readable(local[psf]), todo, rid=image.rid,
                                      product=product, timer=timed,
                                      uncert_path=_readable(local[uncert]) if uncert else None,
                                      error_meshes_path=_readable(local[meshes]) if meshes else None,
                                      min_light=min_light):
            rec = merged.setdefault(m.pos_id, {
                "aid": m.pos_id, "rid": image.rid, "pid": image.pid, "expid": image.expid,
                "sca": image.sca, "fid": image.fid, "band": image.band,
                "mjdobs": image.mjdobs, "mjdmid": image.midpoint, "x": m.x, "y": m.y,
                "psf_flux": math.nan, "psf_fluxerr": math.nan,
                "science_flux": math.nan, "science_fluxerr": math.nan, "flags": 0})
            if product == "diff":
                rec["psf_flux"], rec["psf_fluxerr"], rec["x"], rec["y"] = m.flux, m.fluxerr, m.x, m.y
            else:
                rec["science_flux"], rec["science_fluxerr"] = m.flux, m.fluxerr
            rec["flags"] |= int(m.flags)
    by_aid = {p.pos_id: p for p in todo}
    for rec in merged.values():
        p = by_aid[rec["aid"]]
        rec.update(ra=p.ra, dec=p.dec, time_proc=time_proc,
                   forced_id=fp.forced_measurement_id(image.rid, p.pos_id, p.ra, p.dec))
        for name in ("psf_flux", "psf_fluxerr", "science_flux", "science_fluxerr"):
            if not math.isfinite(rec[name]):
                rec[name] = None
    return list(merged.values())


#: The trigger photometry's fluxes and errors (:func:`measure_triggers`), DN/s until
#: :func:`calibrate_fluxes`: the difference, science and reference images are all on the
#: science image's grid and flux scale, so the trigger's zero point and area factor calibrate each.
TRIGGER_FLUXES = ("apflux", "apfluxerr", "science_flux", "science_fluxerr", "science_apflux",
                  "science_apfluxerr", "ref_flux", "ref_fluxerr", "ref_apflux", "ref_apfluxerr")


def measure_triggers(triggers: list[Source], files: TriggerFiles, diameter: float,
                     reference_background: bool = True, min_light: float = 0.0) -> dict:
    """The triggers' forced photometry at their ``x``, ``y``, set on each in place, instrumental.

    New, not `dev`'s (rapid_docs decision-trigger-forced-photometry). One
    image at a time, each with its published uncertainty image, every
    trigger at once:

    - the positive difference image: the aperture (``apflux``; signed
      sci - ref, so a negative source's is negative), corrected by the
      difference PSF; ``psfFlux`` stays the stored fit;
    - the background-subtracted science image: the PSF fit with the
      science PSF (``science_flux``), none when the image has no psfs
      row, and the aperture (``science_apflux``), corrected by the science
      PSF, else the difference PSF;
    - the gain-matched reference: the PSF fit and the aperture with the
      reference PSF the differencers got (``ref_flux``, ``ref_apflux``),
      none when ``reference_background`` is False (the run subtracted no
      background from the reference).

    Positions are SExtractor's (TODO, alerts-v01.00 to-do item 7: the PSF
    fit's ``xfit``, ``yfit`` once the difference fits are bounded). The
    fluxes stay DN/s, :func:`calibrate_fluxes` takes them to nJy; a
    non-finite one is None, its flag set. Each aperture flux is multiplied
    by its PSF's :func:`~rapidpipe.science.alerts.forced.aperture_correction`.

    Parameters
    ----------
    triggers : list of Source
        The kept triggers, on the image ``files`` holds.
    files : TriggerFiles
        Their image's files, fetched (:func:`trigger_files`).
    diameter : float
        ``[packet] aperture_diameter_px``.
    reference_background : bool, optional
        Whether the run subtracted the reference's background
        (:func:`reference_background_subtracted`).
    min_light : float, optional
        ``[packet] forced_min_psf_light``, for the two PSF fits
        (:func:`~rapidpipe.science.alerts.forced.psfphot`).

    Returns
    -------
    dict
        The manifest's ``trigger_photometry``: what was measured, the
        diameter and each image's aperture correction.
    """
    summary = {"triggers": len(triggers), "aperture_diameter_px": float(diameter),
               "science_psf_fit": files.sci_psf is not None, "reference": bool(reference_background),
               "aperture_corrections": {}}
    if not triggers:
        return summary
    x = np.array([s.x for s in triggers], dtype=float) + 1.0       # 1-based, as fp takes them
    y = np.array([s.y for s in triggers], dtype=float) + 1.0

    def path(url: str) -> Path:
        return _plain(_local(url))

    def aperture(kind: str, image: fp.ChipImage, psf_url: str):
        correction = fp.aperture_correction(*fp.psf_stamp(path(psf_url)), diameter)
        summary["aperture_corrections"][kind] = round(correction, 6)
        flux, fluxerr, flags = fp.apphot(image.data, image.error, image.mask, x, y, diameter)
        return flux * correction, fluxerr * correction, flags

    def put(prefix: str, measured) -> None:
        flux_name, err_name, flags_name = prefix
        for source, flux, err, flags in zip(triggers, *measured):
            setattr(source, flux_name, _finite(flux))
            setattr(source, err_name, _finite(err))
            setattr(source, flags_name, int(flags))

    image = fp.open_image(path(files.diff), path(files.diff_uncert))
    put(("apflux", "apfluxerr", "ap_flags"), aperture("difference", image, files.diff_psf))
    del image

    image = fp.open_image(path(files.sci), path(files.sci_uncert))
    if files.sci_psf is not None:
        put(("science_flux", "science_fluxerr", "science_psf_flags"),
            fp.psfphot(image.data, image.error, image.mask, fp.load_psf(path(files.sci_psf)), x, y,
                       min_light=min_light))
    put(("science_apflux", "science_apfluxerr", "science_ap_flags"),
        aperture("science", image, files.sci_psf or files.diff_psf))
    del image

    if reference_background:
        image = fp.open_image(path(files.ref), path(files.ref_uncert))
        put(("ref_flux", "ref_fluxerr", "ref_psf_flags"),
            fp.psfphot(image.data, image.error, image.mask, fp.load_psf(path(files.ref_psf)), x, y,
                       min_light=min_light))
        put(("ref_apflux", "ref_apfluxerr", "ref_ap_flags"), aperture("reference", image, files.ref_psf))
        del image
    logger.info("trigger photometry: %d triggers, aperture %.2f px, corrections %s%s", len(triggers),
                diameter, summary["aperture_corrections"],
                "" if reference_background else "; reference not measured, its background not subtracted")
    return summary


def reference_background_subtracted(settings: dict) -> bool:
    """Whether the run's difference jobs subtract the reference's background: SWarp's
    ``SUBTRACT_BACK`` (``[difference.swarp] swarp_subtract_back`` not "N") or bkgest
    (``[difference.bkgest] subtract_from_reference``), as the difference stage decides."""
    difference = settings["difference"]
    return (difference["swarp"]["swarp_subtract_back"].strip().upper() != "N"
            or bool(difference["bkgest"]["subtract_from_reference"]))


def _forced_phot(row: dict, exptime: float | None, zptmag: float | None = None,
                 factor: float | None = None) -> ForcedPhot:
    """The forced record of a ``forced`` row, its fluxes in nJy, with its image's exposure time.

    The row's fluxes are instrumental and stay so; the record's are
    calibrated by the measured image's zero point ``zptmag`` and its pixel
    area map's ``factor`` at the row's position (:func:`calibrate_fluxes`),
    null without a zero point. Its mid-time is the row's own ``mjdmid``
    (rapid_docs ``decision-exposure-midpoint``); ``exptime`` serves only a
    row that has none.
    """
    scale = calibration.njy_per_dn_s(zptmag)
    fluxes = {name: calibration.calibrate(row[column], scale, factor)
              for name, column in (("flux", "psf_flux"), ("fluxerr", "psf_fluxerr"),
                                   ("science_flux", "science_flux"),
                                   ("science_fluxerr", "science_fluxerr"))}
    return ForcedPhot(forced_id=row["forced_id"], aid=row["aid"], expid=row["expid"],
                      sca=row["sca"], ra=row["ra"], dec=row["dec"], mjdobs=row["mjdobs"],
                      exptime=exptime, mjdmid=row.get("mjdmid"),
                      time_proc=row["time_proc"], band=row["band"] or None,
                      flags=row["flags"], zptmag=zptmag, pixel_area_factor=factor, **fluxes)


def calibrate_fluxes(read: Read, forced_rows: list[dict],
                     load_map: Callable[[str], np.ndarray | None]) -> tuple[dict[int, tuple], dict]:
    """Convert the set's sources to nJy in place and give each forced row's calibration.

    Every flux a packet carries is calibrated by its own image's zero point
    and pixel area map (rapid_docs ``decision-fluxes-in-njy``). The
    triggers and their objects' members, each once: ``fluxfit``,
    ``fluxerr`` and the trigger photometry's fluxes (:data:`TRIGGER_FLUXES`,
    measured on the trigger's own image, so its zero point and factor
    apply to all three of its images) become nJy and
    ``pixel_area_factor`` the map's value at (``x``, ``y``), so the
    object statistics computed from them at assembly are calibrated too. A
    source whose image has no zero point gets null fluxes. Call it once
    per :class:`Read`.

    Parameters
    ----------
    read : Read
        What the job read; its sources are changed in place.
    forced_rows : list of dict
        The set's ``forced`` rows, unchanged: the table keeps instrumental
        fluxes.
    load_map : callable
        A pixel area map's CRDS name to its array, or None when it cannot
        be had (:func:`area_map_loader`).

    Returns
    -------
    dict
        ``forced_id`` to ``(zptmag, factor)`` of the row's image and
        position, for :func:`_forced_phot`.
    dict
        The manifest's record: the maps named and those that could not be
        had, the counts without a zero point, and ``zero_point_only``:
        each map that could not be had with the images it serves, and
        under a null ``map`` the images that name none. Those images'
        fluxes carry no area factor.
    """
    image_of = {i.rid: i for i in read.images}
    sources = {id(s): s for s in read.triggers}
    for members in read.members.values():
        for _, member in members:
            sources.setdefault(id(member), member)
    positions = {("source", key): (s.pixel_area_map, s.x, s.y) for key, s in sources.items()}
    for row in forced_rows:
        image = image_of.get(row["rid"])
        # a forced row's x and y are 1-based (FITS); a source's x and y are zero-based
        positions["forced", row["forced_id"]] = (image.pixel_area_map if image else None,
                                                 row["x"] - 1.0, row["y"] - 1.0)
    had: dict[str, bool] = {}

    def load(name: str) -> np.ndarray | None:
        area_map = load_map(name)
        had[name] = area_map is not None
        return area_map

    factors = calibration.area_factors(positions, load)
    map_of = {(s.expid, s.sca): s.pixel_area_map for s in sources.values()}
    for row in forced_rows:
        image = image_of.get(row["rid"])
        map_of[row["expid"], row["sca"]] = image.pixel_area_map if image else None
    without: dict[str | None, list[dict]] = {}
    for (expid, sca), name in sorted(map_of.items()):
        if not name or not had[name]:
            without.setdefault(name or None, []).append({"expid": expid, "sca": sca})
    no_zero_point = 0
    for key, s in sources.items():
        scale = calibration.njy_per_dn_s(s.zptmag)
        no_zero_point += scale is None
        s.pixel_area_factor = factors.get(("source", key))
        # the trigger photometry's are None on every source but the triggers; xapflux, xapfluxerr
        # stay instrumental, read only as their ratio
        for name in ("fluxfit", "fluxerr", *TRIGGER_FLUXES):
            setattr(s, name, calibration.calibrate(getattr(s, name), scale, s.pixel_area_factor))
    forced = {row["forced_id"]: (getattr(image_of.get(row["rid"]), "zptmag", None),
                                 factors.get(("forced", row["forced_id"]))) for row in forced_rows}
    record = {"maps": sorted({name for name, _, _ in positions.values() if name}),
              "sources": len(sources), "sources_without_zero_point": no_zero_point,
              "forced_without_zero_point": sum(1 for z, _ in forced.values()
                                               if calibration.njy_per_dn_s(z) is None),
              "maps_missing": sorted(name for name, found in had.items() if not found),
              "zero_point_only": [{"map": name, "images": without[name]}
                                  for name in sorted(without, key=lambda n: n or "")]}
    if no_zero_point or record["forced_without_zero_point"]:
        logger.warning("calibration: %d sources and %d forced rows have no zero point; their fluxes"
                       " are null", no_zero_point, record["forced_without_zero_point"])
    return forced, record


def area_map_loader(settings: dict) -> Callable[[str], np.ndarray | None]:
    """A loader of pixel area maps by CRDS name, for :func:`calibrate_fluxes`.

    A map is read from the reference store's area prefix
    (:func:`rapidpipe.science.references.location`: ``[pixel_area_map]
    store`` when the run names one, else the deployment's) and from nowhere
    else. A map the store lacks is None with a warning, and the fluxes on
    its images are calibrated by their zero points alone: a missing map
    never fails a packet job. A map that is there and cannot be read does.
    """
    store: list[str] = []                       # resolved at the first map: a set that names none needs no store

    def load(name: str) -> np.ndarray | None:
        if not store:
            store.append(references.location(settings, "area"))
        try:
            return calibration.load_area_map(references.read(store[0], name, get))
        except references.MissingReference as error:
            logger.warning("pixel area map: %s; its images' fluxes are calibrated by their zero"
                           " points alone", error)
            return None

    return load


def history(trigger: tuple[int, Source], members: list[tuple[int, Source]],
            window_days: float) -> tuple[list[Source], int]:
    """``prvDiaSources`` and ``nDiaSources`` as of the trigger.

    ``trigger`` and ``members`` are ``(source set job, source)``. Previous
    detections are the members strictly before the trigger and within the
    window, oldest first; the count is every member with ``mjdobs <=
    trigger``, the trigger itself counted once.
    """
    me, trigger = (trigger[0], trigger[1].sid), trigger[1]
    others = [m for job, m in members if (job, m.sid) != me]
    prv = sorted((m for m in others
                  if trigger.mjdobs - window_days <= m.mjdobs < trigger.mjdobs),
                 key=lambda m: (m.mjdobs, m.sid))
    count = 1 + sum(1 for m in others if m.mjdobs <= trigger.mjdobs)
    return prv, count


def detections_of(trigger: tuple[int, Source], members: list[tuple[int, Source]]) -> list[Source]:
    """The detections ``nDiaSources`` counts: the trigger and every other member at or before it.

    The diaObject's per-filter flux statistics are computed over these, so
    they agree with the count where ``prvDiaSources`` is cut to the window.
    """
    me, trigger = (trigger[0], trigger[1].sid), trigger[1]
    return [trigger, *(m for job, m in members if (job, m.sid) != me and m.mjdobs <= trigger.mjdobs)]


def _ss_matches(reader: Any, ra0: float, dec0: float, mjd: float,
                trigger: "tuple[WindowImage, list[Source]] | None", settings: dict) -> tuple[list, dict]:
    """The solar-system matches of every trigger (`dev`'s KONA in the packet job) and the read's record.

    The ``ss`` day at or before the trigger's observation is loaded (the
    oldest day when every day is later), its states moved to the trigger
    image's midpoint (its ``midpointMjd``) with the observatory state from
    the L2 primary header's ephemeris, the chip's cone
    checked, and each trigger associated (:func:`match_ss_predictions`,
    with ``[packet] ss_radius_arcsec``, ``ss_max_matches``,
    ``ss_floor_arcsec``, ``ss_along_nsigma`` and ``ss_along_cap_arcsec``) and flagged
    (:func:`ss_candidate`, ``isSSCandidate``: a trigger of either sign
    inside its first match's ellipse). The record names the day, its epoch and
    object count, the days from the day's noon to the observation
    (negative when the day is the later), the cone, the number
    predicted in it and the kernel set kete ran on (``[packet]
    ss_kernels``). kete is imported at the day's load, after its kernel set
    is staged from the store (:func:`run` names it); a set that is not
    whole raises there, naming the file, and the match is recorded as not
    run.
    """
    if trigger is None:
        raise ValueError("the ss match needs the trigger image and its sources")
    image, sources = trigger
    if not image.l2:
        raise ValueError("the trigger's L2 file is not named; no ephemeris")
    day = reader.day_for(mjd)
    states, hg, info = reader.load(day)
    eph = ephemeris_from_header(l2_primary_header(image.l2), image.midpoint)   # predicted at midpointMjd
    predictions = predict(states, hg, eph, ra0, dec0, float(settings["ss_cone_radius_deg"]))
    radius, n_max = float(settings["ss_radius_arcsec"]), int(settings["ss_max_matches"])
    # A body without the ellipse's keys predates it (2026-12-16): the 0.5 arcsec circle, as it ran.
    floor = float(settings.get("ss_floor_arcsec", SS_CANDIDATE_SEP_ARCSEC))
    nsigma = float(settings.get("ss_along_nsigma", 0.0))
    cap = float(settings.get("ss_along_cap_arcsec", floor))
    matches = []
    for source in sources:
        found = match_ss_predictions(source.ra, source.dec, predictions, radius_arcsec=radius, n_max=n_max,
                                     along_nsigma=nsigma, along_cap_arcsec=cap, floor_arcsec=floor)
        source.is_ss_candidate = ss_candidate(found)
        matches.append(found)
    record = {"release": day, "epoch_jd": info.get("epoch_jd"), "n_objects": info.get("n_objects"),
              "gap_days": round(mjd + 2400000.5 - noon_jd(day), 3), "mid_time": eph.mid_time, "n_in_cone": len(predictions),
              "kernels": settings.get("ss_kernels", references.KERNEL_SET),
              "cone": {"ra": ra0, "dec": dec0, "radius_arcsec": float(settings["ss_cone_radius_deg"]) * 3600.0}}
    return matches, record


def _catalog_matches(catalog: CatalogInput, corners: tuple[float, ...], mjd: float,
                     ra: list[float], dec: list[float], settings: dict,
                     trigger: "tuple[WindowImage, list[Source]] | None" = None) -> tuple[list, dict]:
    """One catalog's matches for every trigger, from the chip's cone of its copy, and the read's record.

    The cone is the footprint's centre and half-diagonal
    (:func:`cone_of_corners`) widened by the match radius and `dev`'s
    slack, and for Gaia by the largest proper motion over the epoch offset
    (`dev`'s rule), so a star that drifts into the chip is fetched. Raises
    when the copy cannot serve the cone (a partition or pixel missing from
    a copy not marked complete), the reader fails, or the slice lacks a
    column the match requires; :func:`_best_effort` turns that into "the
    match did not run".
    """
    name, reader = catalog.name, catalog.reader
    ra0, dec0, radius = cone_of_corners(corners)
    if name == "ss":
        return _ss_matches(reader, ra0, dec0, mjd, trigger, settings)
    record: dict[str, Any] = {"release": getattr(reader, "release", None)}
    dt = 0.0
    if name == "gaia":
        ref_epoch = reader.ref_epoch if reader.ref_epoch is not None else GAIA_DEFAULT_REF_EPOCH
        dt = epoch_offset_years(mjd, ref_epoch)
        radius += GAIA_PM_MAX_ARCSEC_PER_YEAR * abs(dt)
        record["ref_epoch"] = ref_epoch
    match_radius, n_max = float(settings[f"{name}_radius_arcsec"]), int(settings[f"{name}_max_matches"])
    radius += match_radius + NED_CONE_SLACK_ARCSEC
    reads_before = len(getattr(reader, "reads", ()))
    n_reads_before = getattr(reader, "n_reads", 0)
    columns = reader(ra0, dec0, radius)
    if columns is None:
        raise ValueError(f"the copy at {reader.root} cannot serve the cone at {ra0:.5f} {dec0:.5f}")
    if name == "gaia":
        tree = build_gaiacat(columns, dt_years=dt)
        matcher = match_gaiacat
    elif name == "ned":
        tree = build_nedcat(columns, select_hosts=bool(settings["ned_host_selection"]))
        matcher = match_nedcat
    else:
        tree = build_lvscat(columns)
        matcher = match_lvscat
    if tree is None:
        raise ValueError(f"the slice from {reader.root} lacks a column the match requires")
    matches = matcher(ra, dec, tree, radius_arcsec=match_radius, n_max=n_max)
    record.update(rows=int(np.asarray(columns["ra"]).size),
                  cone={"ra": ra0, "dec": dec0, "radius_arcsec": radius},
                  n_reads=getattr(reader, "n_reads", 0) - n_reads_before)
    if hasattr(reader, "reads"):
        record["reads"] = [list(r) for r in reader.reads[reads_before:]]
    return matches, record


def _best_effort(catalog: CatalogInput, corners: tuple[float, ...], mjd: float,
                 ra: list[float], dec: list[float], settings: dict,
                 trigger: "tuple[WindowImage, list[Source]] | None" = None) -> tuple[list, dict]:
    """A catalog's matches, or ``None`` per trigger with the failure recorded, never a raise.

    `dev`'s provider semantics (rapid_docs ``decision-catalog-matches``):
    a catalog match that cannot run ships its field null, the schema's
    "did not run", and the set still issues. The departure from `dev` is
    that the reason is recorded in the manifest beside the catalog's
    name, not only logged.
    """
    if catalog.reader is None:
        return [None] * len(ra), {"error": catalog.error}
    try:
        return _catalog_matches(catalog, corners, mjd, ra, dec, settings, trigger)
    except Exception as exc:  # noqa: BLE001 - the set ships without this match
        logger.warning("%s matching not run for this set (%s: %s)", catalog.name,
                       type(exc).__name__, exc)
        logger.debug("%s matching failure", catalog.name, exc_info=True)
        return [None] * len(ra), {"release": getattr(catalog.reader, "release", None),
                                  "error": f"{type(exc).__name__}: {exc}"}


def run(job: JobContext) -> None:
    t0 = time.perf_counter()
    use_kernels(lambda: references.kernel_set(job.settings), get)    # read only if the ss match runs
    with step("read"):
        read = _read(job)
    read_s = time.perf_counter() - t0
    with step("write_set"):
        summary = write_set(read, job.settings["packet"], job.path, job.prefix, job.dataset,
                            sync_seed=f"{job.job}/{job.attempt}",
                            reliability=reliability(job.settings),
                            load_map=area_map_loader(job.settings),
                            reference_background=reference_background_subtracted(job.settings))
    with step("manifest"):
        job.write_manifest(packet_outputs(job.settings["packet"]),
                           packet=summary, reads=read.reads,
                           metrics={"n_packets": summary["packets"],
                                    "n_packets_snr_gt20": summary["packets_snr_gt20"],
                                    "packet_read_s": round(read_s, 3),
                                    **{f"packet_{k}": v for k, v in summary["timing_s"].items()}})


def pipeline_version(run_revision: str) -> str:
    """The alerts' ``pipelineVersion``: the first 8 hex of ``RAPID_SOURCE_REVISION``, else of the run's.

    The image sets ``RAPID_SOURCE_REVISION`` to the commit it was built
    from; a process without it (``job local`` from a checkout) falls back
    to ``runs.revision``, which ``run create`` never leaves empty. Never
    null in 00.10. ``rapidpipe``'s own version is not used, as it has
    stayed 0.1.0 (rapid_docs decision-alert-provenance-fields).
    """
    revision = os.environ.get("RAPID_SOURCE_REVISION", "").strip() or run_revision.strip()
    if not revision:
        raise ValueError("no pipeline version: RAPID_SOURCE_REVISION is unset and the run has no revision")
    return revision[:8]


def reliability(settings: dict) -> tuple[float, str]:
    """A scored trigger's ``(reliabilityThreshold, reliabilityVersion)``, `dev`'s ``[ALERTS]`` rule.

    ``[packet] rb_threshold``, and ``rb_version`` or, when empty, the
    version of the ``[difference.rubrat]`` model (the last path component of
    its ``model_prefix``, else of its ``model_key``).
    """
    rubrat = settings["difference"]["rubrat"]
    version = (settings["packet"]["rb_version"]
               or version_of(rubrat["model_prefix"] or rubrat["model_key"]))
    return float(settings["packet"]["rb_threshold"]), version


def write_set(read: Read, settings: dict, path: Path, prefix: str, dataset: str,
              sync_seed: str, reliability: tuple[float | None, str | None] = (None, None),
              load_map: Callable[[str], np.ndarray | None] = lambda name: None,
              reference_background: bool = True) -> dict:
    """Build the packet set from what was read; write its files under ``path``.

    ``prefix`` is ``path``'s URL, recorded in the index. ``reliability`` is
    stamped on every scored trigger (:func:`reliability`). ``load_map``
    gives a pixel area map by its CRDS name (:func:`area_map_loader`; the
    default loads none, so fluxes are calibrated by zero point alone).
    ``reference_background`` says whether the run subtracted the
    reference's background (:func:`reference_background_subtracted`): the
    trigger photometry measures the reference only then. Returns the
    manifest's ``packet`` summary: counts, the Avro size and the timing.
    """
    trigger_mjd = read.trigger_image.mjdobs
    files = trigger_files(read.trigger_image)
    time_proc = float(Time.now().mjd)  # one timeProcessedMjd for the set
    min_light = float(settings.get("forced_min_psf_light", 0.0))  # a run's body from before the key: no cut
    timing = {}

    t0 = time.perf_counter()
    with step("forced"):
        window = [i for i in read.images
                  if trigger_mjd - float(settings["forced_window_days"]) <= i.mjdobs
                  <= trigger_mjd + TRIGGER_EPSILON_DAYS]
        aids = sorted({read.aid_of[s.sid] for s in read.triggers})
        positions = [fp.Position(aid, *read.objects[aid][:2]) for aid in aids]
        forced_rows, measured = measure_forced(window, positions, read.reuse, time_proc,
                                               keep=frozenset(files.urls()), min_light=min_light)
        for row in forced_rows:                      # filed under its object's field, as reused rows are
            row["field"] = read.field_of[row["aid"]]
        forced_rows.sort(key=lambda r: (r["aid"], r["mjdobs"], r["rid"]))
    timing["forced_s"] = time.perf_counter() - t0

    t0 = time.perf_counter()
    with step("matching"):
        ra = [s.ra for s in read.triggers]
        dec = [s.dec for s in read.triggers]
        n_triggers = len(read.triggers)
        matches: dict[str, list] = {kind: [None] * n_triggers for kind in CATALOG_KINDS}
        records: dict[str, dict] = {}
        if read.triggers:
            for kind, catalog in read.catalogs.items():
                matches[kind], records[kind] = _best_effort(
                    catalog, read.trigger_image.corners, read.trigger_image.midpoint, ra, dec, settings,
                    trigger=(read.trigger_image, read.triggers))
        gaia, ned, lvs, ss = (matches[kind] for kind in ("gaia", "ned", "lvs", "ss"))
        refcat = load_refcat(str(read.refcat_path)) if read.refcat_path else None
        refs = (match_refcat(ra, dec, refcat, radius_arcsec=float(settings["refcat_radius_arcsec"]),
                             n_max=int(settings["refcat_max_matches"]))
                if refcat is not None and read.triggers else [None] * len(read.triggers))
    timing["matching_s"] = time.perf_counter() - t0

    t0 = time.perf_counter()
    with step("cutouts"):
        half = int(settings["stamp_half_width"])
        stamps = {}
        for kind, stamp_url in zip(("difference", "science", "template"),
                                   cutout_files(read.trigger_image.diff, read.trigger_image.published)):
            stamp_path = _local(stamp_url)
            stamps[kind] = load_fits_image(_plain(stamp_path))
            if stamps[kind][0] is None:  # the trigger's own images are required, not optional
                raise ValueError(f"the trigger's {kind} image {stamp_path} could not be read")
    timing["cutouts_s"] = time.perf_counter() - t0

    t0 = time.perf_counter()
    with step("trigger_photometry"):  # before the calibration, which takes these to nJy
        # a run's body from before the key has none: the shipped diameter
        trigger_photometry = measure_triggers(read.triggers, files,
                                              float(settings.get("aperture_diameter_px", 6.0)),
                                              reference_background=reference_background,
                                              min_light=min_light)
    timing["trigger_photometry_s"] = time.perf_counter() - t0

    t0 = time.perf_counter()
    with step("calibration"):  # every flux a packet carries to nJy; the forced rows stay instrumental
        forced_calibration, calibrated = calibrate_fluxes(read, forced_rows, load_map)
    timing["calibration_s"] = time.perf_counter() - t0

    exptime_of = {i.rid: i.exptime for i in read.images}  # each forced row's image, by rid
    forced_by_aid: dict[int, list[dict]] = {}
    for row in forced_rows:
        forced_by_aid.setdefault(row["aid"], []).append(row)

    t0 = time.perf_counter()
    with step("assembly"):
        schema = load_schema()
        version = pipeline_version(read.revision)  # one for the set
        name = f"{read.key['expid']}-{read.key['sca']}-{read.key['fid']}.avro"
        (path / "packets").mkdir()
        avro = path / "packets" / name
        order, external = [], []
        cutout_s = 0.0
        with avro.open("wb") as stream:
            container = AlertContainer(stream, schema, sync_marker=sync_marker_for(sync_seed))
            for source, gaia_matches, ned_matches, lvs_matches, ss_matches, ref_matches in zip(
                    read.triggers, gaia, ned, lvs, ss, refs):
                aid = read.aid_of[source.sid]
                ra0, dec0, sums = read.objects[aid]
                members = read.members.get(aid, [])
                prv, count = history((read.source_job, source), members,
                                     float(settings["prv_window_days"]))
                stats = {k: None if math.isnan(v) else v for k, v in sums.statistics().items()}
                obj = ObjectRecord(aid=aid, ra0=ra0, dec0=dec0, nsources=count,
                                   stdevra=stats["stdevra"], stdevdec=stats["stdevdec"],
                                   meanra=stats["meanra"], meandec=stats["meandec"],
                                   ncoverage=read.coverage.get(aid))
                c0 = time.perf_counter()
                with step("cutouts"):
                    cutouts = Cutouts(**{kind: extract_stamp(pixels, source.x + 1.0, source.y + 1.0,
                                                             header=header, half_width=half)
                                         for kind, (pixels, header) in stamps.items()})
                cutout_s += time.perf_counter() - c0
                lo = trigger_mjd - float(settings["forced_window_days"])
                forced = [_forced_phot(r, exptime_of.get(r["rid"]), *forced_calibration[r["forced_id"]])
                          for r in forced_by_aid.get(aid, [])
                          if lo <= r["mjdobs"] <= source.mjdobs + TRIGGER_EPSILON_DAYS]
                alert = assemble_alert(source, obj, prv, ss_matches=ss_matches, ref_matches=ref_matches,
                                       ned_matches=ned_matches, lvs_matches=lvs_matches,
                                       gaia_matches=gaia_matches,
                                       cutouts=cutouts, forced=forced, time_proc=time_proc,
                                       reliability=reliability,
                                       detections=detections_of((read.source_job, source), members),
                                       pipeline_version=version)
                container.write(alert)
                container.flush()  # one record per block: the index's locator is exact
                order.append((source, aid))
                # One row per catalogue entry of this source: an LVS galaxy is a NED object under
                # the same name, and one import job registers both copies, so a source matched in
                # both would otherwise be in `external` twice (run 241). The NED-LVS row wins:
                # LVS is a subset of NED, so anything matched there can be looked up in NED, and
                # LVS carries the more (Emily, 2026-11-14). The kinds are visited in that order of
                # preference, a later kind replacing an earlier one under the same key.
                rows: dict[tuple[int, str], dict] = {}
                for kind, found in (("gaia", gaia_matches), ("ned", ned_matches), ("lvs", lvs_matches),
                                    ("ss", ss_matches)):
                    for m in found or ():
                        catid = (str(m.source_id) if kind == "gaia" else m.designation
                                 if kind == "ss" else m.prefname)
                        rows[(read.catalogs[kind].job, catid)] = {
                            "catid": catid, "ra": m.ra, "dec": m.dec, "sep": m.sep, "pa": m.pa,
                            "source_job": read.source_job, "sid": source.sid,
                            "catalog_job": read.catalogs[kind].job}
                external.extend(rows.values())
    timing["cutouts_s"] += cutout_s
    timing["assembly_s"] = time.perf_counter() - t0 - cutout_s

    with step("index"):
        with avro.open("rb") as stream:
            blocks = [(b.offset, b.size, b.num_records) for b in fastavro.block_reader(stream)]
        if len(blocks) != len(order) or any(n != 1 for *_, n in blocks):
            raise RuntimeError(f"{avro}: {len(blocks)} blocks for {len(order)} records")
        url = prefix + f"packets/{name}"
        index = [{"dataset": dataset, "expid": read.key["expid"], "sca": read.key["sca"],
                  "fid": read.key["fid"], "object_job": read.object_job[aid], "aid": aid,
                  "field": read.field_of[aid],
                  "source_job": read.source_job, "sid": source.sid,
                  # the packet's midpointMjd
                  "trigger_mjd": midpoint_mjd(source.mjdobs, source.exptime, source.mjdmid),
                  "band": source.band, "schema_version": VERSION, "filename": url,
                  "byte_offset": offset, "byte_length": size}
                 for (source, aid), (offset, size, _) in zip(order, blocks)]

        image = read.trigger_image
        packet_set = {"dataset": dataset, "expid": read.key["expid"], "sca": read.key["sca"],
                      "fid": read.key["fid"], "source_job": read.source_job, "trigger_mjd": image.midpoint,
                      "band": image.band, "schema_version": VERSION, "npackets": len(index),
                      "filename": url, "index_filename": prefix + "packets.parquet"}
        for rows, schema, filename in (([packet_set], SET_SCHEMA, "packet_set.parquet"),
                                       (index, INDEX_SCHEMA, "packets.parquet"),
                                       (forced_rows, FORCED_SCHEMA, "forced.parquet"),
                                       (external, EXTERNAL_SCHEMA, "external.parquet")):
            pq.write_table(pa.Table.from_pylist(rows, schema=schema), path / filename)
    return {"avro": f"packets/{name}", "avro_bytes": avro.stat().st_size,
            "flags_zero": read.flags_zero, "packets": len(order),
            "triggers_dropped_by_cap": read.capped,
            "packets_snr_gt20": sum(1 for source, _ in order
                                    if source.fluxerr and source.fluxfit / source.fluxerr > 20),
            "window_images": len(window),
            "window_without_science_psf": sum(1 for i in window if i.sci_psf is None),
            "forced_rows": len(forced_rows),
            "forced_measured": measured, "forced_reused": len(forced_rows) - measured,
            "forced_in_database": forced_in_database(settings),
            "trigger_photometry": trigger_photometry,
            "calibration": calibrated,
            **{f"{kind}_matches": sum(len(m) for m in matches[kind] if m) for kind in CATALOG_KINDS},
            "catalogs": records,
            "catalogs_failed": sorted(kind for kind, r in records.items() if "error" in r),
            "timing_s": {k: round(v, 3) for k, v in timing.items()}}
