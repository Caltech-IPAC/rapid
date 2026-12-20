"""The fetch duty: RAPID's own copy of delivered L2, one unmasked FITS for each delivered version.

(Written before the code, from the measurements of the card vpo-fetch's first task, 2026-12-20;
the code follows in the same module.)

What it keeps
-------------
For every L2 version the catalogue duty has recorded and a selection takes, one FITS file made
by the pipeline's own converter (:func:`rapidpipe.science.intake.asdf_to_fits` with
``dq_mask_bits = 0`` and no ghost box) and gzipped at level 1 with a zero gzip time. Nothing is
masked, shifted or offset: masking happens where an image is read. Every array of the L2 file is
kept as an image HDU: ``SCI`` (the L2 DN/s times ``EXPTIME``), ``ERR``, ``VAR_POISSON``, ``CHISQ``,
``DUMO``, ``DQ``, ``DQ2``, ``AMP33``, the reference-pixel borders and their DQ, and
``JUMP_INDICES``. Every scalar of ``meta`` becomes a primary card. What the conversion drops is
the gWCS, replaced by its FITS-SIP fit to fifth order within 0.1 px, and the metadata with no
scalar form (arrays, and lists longer than eight). The SOC's ASDF file is not kept. The duty
decides nothing about processing.

The source and what ties a download to a version
------------------------------------------------
The archive's door is MAST's ``retrieve_product?product_name=<file set>_cal.asdf``. It answers
307 with the open bucket's object for a file in the public release, or a presigned URL on the
archive's private L2 bucket for a newer file. The presigned URL names the host with ``:443``.
Python's urllib sends that port in ``Host``, and the private bucket answers 403. So the duty
follows the redirect itself and removes the default port. Each object carries, in its own
metadata, ``file_creation_timestamp`` (the stamp), ``content-md5`` (hex MD5 of the bytes), its
size and its entity tag. The file carries its own ``meta.file_date``.

A download is the version's when all three hold:

1. the MD5 of the bytes equals the object's ``content-md5`` (else the download failed);
2. the file's ``meta.filename`` is ``<file set>_cal.asdf``;
3. ``0 <= catalogue filedate - file's own file_date <= TIE_SECONDS`` (10 s).

The catalogue's ``filedate`` is the date of whichever file of the set the search row stands for
(``fileType``). On a row for the L4 segmentation map it ran 0.94 to 2.63 s after the L2's own
date, on 360 of 360 science-set rows. On a row for the L2 itself it was equal, on 28 of 28. The
object's stamp was 0.46 to 1.06 s after the file's own date on all 388.

When the check fails:

- **The file is newer than the row** (its own date is later than the row's ``filedate``). The
  archive has replaced the row's delivery, and the archive serves only the newest file under a
  name. So the row is recorded ``missing`` at source with the newer file's identity, and it is
  never filled with the later bytes. Those bytes are kept under whichever row they tie to. If no
  catalogue row of the file set ties to them, they are kept under their own date with
  ``confirmed`` false: the catalogue's key could not be confirmed.
- **The file is older than the row by more than** ``TIE_SECONDS``. The archive serves an older
  delivery than the catalogue lists. If those bytes are already kept for the file set (equal
  ``content-md5``), the row is recorded as that copy and nothing is written. Otherwise the row
  stays outstanding with the reason, and a later pass tries it again.

The key layout of a kept copy
-----------------------------
``<store bucket>/l2/<file set>/<the file's own file_date, digits only>.fits.gz``, for example
``l2/r0104306003001005001_0001_wfi08_f158/20261215T055156091.fits.gz``. The bucket is the duty
store's own (``RAPIDPIPE_VPO_ROOT``, ``s3://<kept bucket>/soc/``), and ``l2/`` sits beside
``soc/``, so the deployment supplies nothing new. Keys are named by the file's own date, so two
catalogue rows of one delivery share one object, and a redelivery gets a new key. Every write is
put-once (``If-None-Match: *``). Each object's S3 metadata carries its record's identity:
``sha256`` (of the stored bytes), the source's ``content-md5``, stamp and ``file_date``, and the
converter's commit.

The record
----------
``tables/fetch.parquet`` in the duty store. It is one row for each catalogue version a selection
has taken that a pass has tried, and it is rewritten at the end of each pass and every
``RECORD_EVERY`` versions. Its columns:

- the catalogue's version key: ``fileSetName``, ``filedate``, ``productLevel``;
- ``selections``: the names that took it;
- ``state``: ``kept``, ``missing`` or ``failed``;
- ``reason``: for ``missing`` and ``failed``;
- ``attempts``, ``first_tried``, ``last_tried``;
- for a kept copy: ``key``, ``bytes``, ``sha256`` (of the stored bytes), ``confirmed``;
- from the source: ``source_bucket``, ``source_key``, ``source_bytes``, ``source_etag``,
  ``source_md5``, ``source_stamp``, ``source_file_date``;
- ``fetched_at``, ``kept_at``, ``converter`` (``RAPID_RELEASE_IDENTITY``, the commit);
- ``download_s``, ``convert_s``, ``upload_s``.

The selections
--------------
``rapidpipe/vpo/fetch.toml``, one table for each named selection under ``[selections]``:

- ``on``: true or false;
- any catalogue column with a list of accepted values (any of);
- ``exposure_start_after`` and ``exposure_start_before`` (UTC, exclusive).

Every selection takes only rows with L2 (``l2``). A version is taken when any selection that is
on matches it, and it is taken once. A selection with no conditions takes every L2 version, so
taking everything is a change of this file, not of code. The first two::

    [selections.science]       # the ice characterization pointing at NGC 6811, F158, since the pause
    on = true
    program = [1043]
    optical_element = ["F158"]
    exposure_start_after = "2026-11-28T18:55:00"

    [selections.live]          # the survey's first deep-tier XMM-LSS passes, F087 and F146
    on = true
    program = [1400]
    pass = [61, 62]
    optical_element = ["F087", "F146"]
    exposure_start_after = "2026-12-23T16:47:00"
    exposure_start_before = "2026-12-25T06:22:00"

``pass`` 61 and 62 are site segments ``1400.1.61.1`` (2026-12-23 16:47:37 to 12-24 11:21:18) and
``1400.1.62.1`` (12-24 11:48:18 to 12-25 06:21:59), both XMM-LSS and both F087 and F146 in the
APT version of 2026-12-20. Pass numbers change between APT versions, so the time bounds stay as
well.

A pass, in order
----------------
1. Read the catalogue's ``tables/exposures.parquet`` and this duty's record. With the duty
   paused, nothing (the VPO's machinery).
2. The outstanding versions: those the selections take, less those recorded ``kept`` or
   ``missing``. A ``failed`` version is outstanding, and no number of failures retires it.
3. Reconcile: list ``l2/<file set>/`` for each outstanding file set. A kept object with no record
   is checked: its size against its length, and its metadata's ``sha256`` and source identity
   against the catalogue row by the tie above. If it passes, it is recorded ``kept``; if not, it
   is reported as a conflict in the pass line and left as it is. Nothing is rewritten.
4. Work off the rest, oldest ``first_seen`` first, ``WORKERS`` (4) at once. That is the most
   downloads from one place the card allows. Each version goes through: the redirect, the
   download with its MD5, the tie, the conversion, gzip, SHA-256, a put-once write, and its
   record row. A failure is recorded with its reason and holds no other version. A refusal or a
   throttle from the archive (403 or 429 on the door, 503 SlowDown) stops the pass and is
   reported, not retried within it.
5. Stop taking new versions after ``MAX_VERSIONS`` (1,000) or once ``STOP_AFTER`` (2,700 s, three
   quarters of the hour) has passed, and let those in hand finish. So no pass outlives its
   interval.
6. Write the record, then return the line's ``did``: ``kept``, ``missing``, ``failed`` (versions
   now failing), ``conflicts``, ``taken`` (this pass), ``backlog`` and ``oldest_hours``. A second
   pass with nothing changed reads, finds nothing outstanding, writes nothing and returns zeros.

The backlog figure
------------------
``backlog`` is the number of versions the selections take that are neither kept nor ``missing``
at source. ``failed`` versions count. ``oldest_hours`` is the age, at the pass, of the oldest of
them, counted from its ``first_seen`` in the catalogue. Rows of the catalogue's first poll
carry no ``first_seen``, and for them the first poll's time is used (``poll/`` keys' oldest,
``2026-12-20T04:03:37Z`` in ``dev``). An empty backlog has no age. ``vpo status`` shows both
figures from the last pass's line.

Where it runs, and why
----------------------
In the duty's own pass on the admin host, inside the pipeline image as every duty runs. The rule:
the pass must keep at least 800 versions an hour, which is twice the live set's estimated 400 an
hour (45,000 detector images in 112 hours). On ``dev``'s admin host, 16 versions of the science set (8
from each bucket), 4 at once, took 46.6 s, which is 1,235 an hour. One version, single file: the
download takes 2.3 s from the open bucket and 3.8 s from the private one, the conversion 1.0 s,
gzip 4.5 s and the upload 1.9 s, at a peak of 700 MiB. Conversion as Batch jobs is not needed at
this rate.
"""
