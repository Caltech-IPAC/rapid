"""The loop: ``rapidpipe loop``, one verb that carries a selection one stage forward per pass.

The live run admits what is new under its source
root, and each stage runs when its inputs are official. Association is in
the difference job, so epochs need no order: the
loop's only waits are the reference's frames and the queue. One pass, :func:`run_pass`, reads the source root's listing of the
selected filters' observations (:func:`list_stems`) and one snapshot of the
tables (:func:`snapshot`), resolves the exposure ids of the new stems' names
(:func:`exposure_ids`, committed before anything is submitted), decides every
submission from them (:func:`plan`, pure), submits each through the caller's ``submit``
without waiting. The verb repeats passes until one finds nothing new,
nothing pending and nothing to submit (drained).

A loop asked to drain (``draining``, which the verb answers true once its
process has received SIGUSR1) takes nothing more in and finishes what it
has: from the moment of the request no ``psf``, ``intake``, ``reference``
or ``difference`` job is submitted, the rest of a pass part-way through its
submissions included, while every difference already submitted still gets
its packet job when it publishes, however many passes later, and a
difference or packet job whose container died is still rerun once; a
``psf``, ``intake`` or ``reference`` job whose container died is not, and
is reported failed. Each pass from the request on reports ``"draining":
true`` and, under ``left``, the work the request left out by stage: the
stems not taken in, and the psf, reference and difference jobs planned and
not submitted (with the differences deferred). The drain is done, and the
pass reports ``drained``, once a draining pass finds nothing pending and no
packet job to submit.

The selection (filters, SCAs, pointings, passes) is the operator's instruction for
this invocation, recorded in every pass's summary; it is not part of the
run's recipe and widening it changes nothing in the run's settings body.
A pointing is ``VVV_EEEE``, a visit and exposure, the same in every pass
of a filter; a pass is the survey's (the stem's three digits after the
plan), so a sampled proof of a few epochs is ``--passes 1,2,3,4``.

With ``[intake] reader = "openuniverse"`` the source root holds
OpenUniverse ``simple_model`` files, ``<filter>/<pointing>/roman_tds_<filter>
_<pointing>_wfi<sca>_simple.asdf`` with the filter in the RAPID spelling
(``H158``): ``--filters`` stays in the pipeline's names (``F158``) and is
mapped for the listing, a pointing is the survey's observing-sequence row
(``1012``), and there are no passes. With ``rimtimsim`` the source root
holds RimTimSim's lite files,
``rimtimsim_WFI_<filter>_SCA<NN>_<exposure>_lite.fits.gz``, flat; a pointing
is GBTDS's exposure number (``411``), and there are no passes.
With ``socsims-lite`` the source root holds socsims lite files,
``<SOC stem>_cal_lite.fits.gz``, flat, listed and selected as the SOC's.

``--exposures`` bounds the selection by the exposure's name, the stem with
its detector and its file-kind suffix removed (:func:`stem_ids`):
comma-separated prefixes, a stem or row admitted when its name starts with
any of them, with the other terms. A SOC name runs program, plan, pass,
segment, observation, visit and exposure in that order, so a prefix is a
stretch of that hierarchy: pass 2 of r00342 whole is ``r0034201002``, and
pass 5 observation 3 visit 61 is ``r0034201005001003061``. An exposure's
``expid`` is the integer ``exposure_ids`` handed out for its name in the
dataset and carries no meaning; nothing here reads one's digits.

``--programs`` selects programs within the dataset, comma-separated
program numbers (``1049,1018``, or ``-2``), all by default. A stem's program
is the one intake will write for it: the run's ``[intake] program_id`` when
its dataset sets one, else the SOC stem's own five digits; a stem with
neither is not admitted. An official L2 row's program is its exposure's
official ``exposures`` row's ``program_id``; a row whose exposure has no
official row yet is not selected until it has one. So references are built
only from the selected programs' frames and only their images are
differenced and packeted, while an official reference of the field, built
from any program, is reused. A difference job matches its sources against
the dataset's objects of every run, whatever program founded them.

Every term is ``all`` when left out. ``--stems`` names files by
stem, comma separated or ``@FILE`` with one per line: the listing is cut to
them and an official row is selected when its exposure name, SCA and filter
are a named stem's. ``--mjd LO-HI`` bounds the official rows by ``mjdobs``,
inclusive; ``--dates LO..HI`` is the same window as UTC dates, both days
included. Neither bounds the files to ingest, since a stem carries no date:
intake takes every new file of the other terms and the window applies from
the reference on. ``--dry-run`` (:func:`dry_run`) prints one pass's plan and
does nothing: it reads the ids ``exposure_ids`` already holds and assigns
none, so an exposure never seen plans with ``expid`` null and is named under
``unassigned``; ``--local`` runs each planned submission here through ``job
local``'s path, in stage order, with no Batch, no reconcile and no rerun,
passes repeating at once
until one drains; ``--stage NAME`` (:func:`cut_to_stage`) keeps one stage's
submissions and, since such a pass cannot drain, implies ``--once``.

"Pending" is a job of the run in state ``launched`` or ``running``. A job
of the run in state ``failed`` is reported (``failed``, with its scope) and
not resubmitted, and the work that does not depend on it goes on, so a
selection drains around it: its key counts as taken until a person reruns it (``job run --job <id>``, or
``job submit --job <id>`` on Batch, which marks the row ``launched``). The one exception is a container
that died for a reason not the code's (Batch ended it while its row was
``launched`` or ``running``: a host reclaimed, a task that failed to start,
a kill): the pass resubmits it once, its Batch job named with
:data:`RERUN_SUFFIX`, and holds it pending; if the rerun's container dies
too, the job stays ``failed``.

Two failed jobs do not hold their key. A row marked :data:`NEVER_SUBMITTED`, whose
launcher died before anything was started, is planned again as if it were not there;
until its intake is made again no reference is planned. A reference refused for its
coverage is planned again once the selection gives it a frame it did not have.

A pass submits at most the run's ``[batch] max_submissions_per_pass``, in
stage order; the rest are ``deferred`` to the next pass. It makes the run's ``[batch]
submissions_at_once`` of them at a time (:func:`submissions_at_once`), one without the key.
A submission that fails fails its own job: with several at a time the pass goes on
with the others, begins no more once that many have failed, since then the fault is
not one job's, and ends by raising the first error.

A pass submits a difference only while the run's differences in Batch
(pending: submitted and not ended) number fewer than the run's ``[batch]
max_differences_in_flight`` (:data:`DIFFERENCES_IN_FLIGHT` for a run whose
settings lack the key); the rest are ``deferred_differences``, planned again
by the next pass. It guards against the publish queue feeding itself on
overlapping sky: a difference publishes under the locks of its fields, about
two publishers hold them at once however many wait, and a waiting job holds
its Batch slot until Batch's attempt limit ends it. The ceiling is that
publish step, not this number, and a run on sky that does not overlap
raises it by ``--set`` at ``run create``. No other stage is capped.

Spot takes bulk work, and only when the run's ``[batch.spot]`` names a ``queue``,
or the products duty's does (:func:`assign_queues`, :func:`reconcile`):

- queue by backlog: a stage's submission goes to the Spot queue while
  more than ``backlog`` of that stage's jobs are still to submit, those the
  pass puts off for want of room included, else to the prompt queue, so each
  stage's last wave is on-demand, and so is a small one;
- one attempt on Spot: a Spot submission carries a one-attempt retry
  strategy, and a Spot Batch job that ends with its row unpublished, for
  any reason (a reclaim, exit 75, ``Task failed to start``, the code's own
  failure) but a refusal for coverage, which is an answer, is the job's one
  rerun, on the prompt queue under the job definition's own retries;
- hedge: a Spot job not started, or not finished, ``hedge_factor`` times
  the stage's median ``container_seconds`` (``job_metrics``, the run's
  survey) after it was submitted or started is terminated and rerun on the
  prompt queue the same way, ``hedged`` on its submission's record;
- measure: every pass reports the run's submissions per queue, reclaims,
  hedges, lost job-hours and the fill time to 1,000 vCPU
  (``rapidpipe.foundation.attempts.report``) under ``attempts``, and the
  pass's own submissions by queue under ``queues``.

Each pass first reads Batch for the run's unpublished jobs that carry a
``batch_job_id`` (:func:`reconcile`, one ``describe-jobs`` call per hundred
ids), one lookup read two ways: a Batch job that has ended while its row is
still ``launched`` or ``running`` is a container that ended without ``job
run`` recording it, and the row is marked ``failed`` with Batch's status
and reason in ``refusal``; a row ``job run`` marked ``failed`` whose Batch
job is still queued or running is Batch's own retry (exit 75) in flight,
and the pass holds it pending. Once Batch has ended, the job's own record
is the authority.

One pass, in order:

- ``psf``: a job per (filter, SCA) of the new stems whose science
  ``psfs`` key has no official row, scoped to the first new stem of that
  SCA and expecting the key unbound, unless a ``psf`` job of this run
  already serves the pair (pending, failed or published). That SCA's stems
  wait for intake until the row is official. (A reference PSF is the
  difference job's own measurement or an imported set's row, never this
  job's.)
- ``intake``: a job per listed ``_cal.asdf`` stem the selection admits for
  which no intake job of the dataset is published and no intake job of this
  run exists, and whose filter and SCA have official PSFs, at most
  ``max_intake``; its scope carries its exposure's ``expid``, the id the
  pass resolved for the stem's name before it planned; it names the science
  PSF of its filter and SCA, and expects the ``exposures`` key only when
  nothing holds or claims it (the 18 SCAs of an exposure share it, and
  their intakes share the id); with the dataset's ``gaia`` catalog
  official, it names that too, for the intake's WCS offset metric.
- ``reference``: a job per (field, filter) that a selected official L2
  row has as its own ``field`` (with the bound, a row at or after it), no
  official reference and none pending or failed, while no intake of the
  run is pending (so a reference coadds every epoch a drain admits). Its
  frames are the selected official rows of the filter, of any SCA, whose
  ``overlapfields`` list the field, in ``mjdobs`` order, at least
  ``[reference.selection] min_frames`` of them; its scope's SCA is the first in order among the
  rows that will be differenced against it. A dithered visit's later
  epoch so gets a reference from earlier epochs centred in other fields.
  With ``[reference.psfcat] enabled`` its PSF follows ``[difference]
  reference_psf``: it names the official science ``psfs`` row of its
  filter and scope SCA under ``"measured"`` and ``"science"``, the run's
  set's row under ``"precomputed"`` and under ``"measured"`` with a set
  named, and under ``"measured"`` it expects the 18 reference ``psfs``
  keys of set ``refimage-<field>-<filter>`` its measured PSF binds, each
  naming the binding it replaces. A missing set row stops the pass with
  ``NotFound``; a missing science row plans a ``psf`` job for the pair
  from one of the reference's stems (unless one of the run serves it) and
  holds the reference under ``held`` until the row is official. A
  reference graded status 0 is published with its binding refused, so it
  is reported under ``failed``, holds its field and filter in the run, and
  gets no difference.
- With ``[reference.selection] selection_type = "coverage"``
  (``rapidpipe.products.coverage``) the frames are chosen by how much of the
  reference they cover: the candidates are the selected official rows of the
  filter whose ``overlapfields`` meet any tile under the reference's
  footprint, walked in ``mjdobs`` order, then distance from the reference's
  centre, then L2 key; a frame whose footprint misses the reference is
  skipped, and selection stops once ``max_coverage_fraction`` of its pixels
  reach ``max_coverage_depth`` or at ``max_frames``. The job names exactly
  the selected frames, and ``min_frames`` is not used. A field whose
  estimated fraction at ``min_coverage_depth`` is below
  ``min_coverage_fraction`` less ``coverage_estimate_tolerance`` gets no job
  and is reported under ``held`` ("estimated coverage X < Z"), with or
  without the bound, every pass, so it is planned once enough frames arrive.
  A reference job whose coadd measures short of ``min_coverage_fraction``
  fails (exit 65, the measured fraction its reason); it is planned again only
  when these rules choose a frame that job was not given.
- With ``[reference.selection] before_mjd`` set, the reference's epochs are
  bounded: it names only those rows with ``mjdobs < before_mjd``, and
  waits until the selection's intake has drained (no
  listed stem of the selection unpublished and no intake of the run
  pending: a pass admits at most ``max_intake`` stems, so a pass with no
  intake pending alone does not mean every pre-bound epoch is in). A field
  with fewer than ``min_frames`` such rows once the intake has drained gets
  no reference and is reported under ``held`` with the reason, every pass;
  it does not stop the drain. Rows before the bound are the reference's:
  they get no difference or packet.
- A pass handed its references' frames (``given``, :func:`handed_frames`)
  chooses none itself: none of the rules above for which references are
  planned, from which frames and when apply, the wait for the intake's
  drain included. A reference is planned for each field and filter handed,
  from exactly the frames handed, once each has an official L2 row in the
  dataset, and is reported under ``held`` until then with what it waits
  for; one refused for its coverage is planned again only when handed other
  frames. Handed frames for no reference, the pass plans none. Under
  ``"doubling"`` what is handed is the delivered side itself
  (:func:`hand_over`): its generations, each tile's built in order from
  exactly their frames, one with a frame whose intake failed for good or
  refused for its coverage passed over; and what each of its images is searched
  against, which the same image here follows. No history is planned on a tile
  while the delivered side may still build a generation of it, as it stands at
  this side's clock where the two replay.
- ``difference``: a job per official L2 row whose field has an official
  reference and whose key has no official difference and no difference job
  of this run pending or failed. It associates its sources with the
  field's objects as they stand when it reads them, in any order. Under
  ``[difference] reference_psf = "precomputed"``, and under ``"measured"``
  with a ``reference_psf_set`` named (its fallback), it also names the
  official reference ``psfs`` row of that set, filter and SCA; with none
  official the pass stops with ``NotFound``, as for a missing science PSF.
- With ``[reference.generations] rule = "doubling"``
  (:mod:`rapidpipe.foundation.generations`) a tile's reference is built in
  generations: one job a tile at a time, the lowest generation due, from the
  coverage selection's choice among its first n passes' frames, its scope
  carrying n and those passes, and expecting the binding it replaces. None is
  planned while a file of the selection is still to be taken in, but for one
  whose PSF's job failed. An image is differenced against the one generation
  made from the passes before its own (``purpose`` ``search`` in the job's
  scope), waits for it, or is not searched; the pass's ``images`` counts each,
  the last by reason. A packet is planned from a search alone and names that
  search's own reference, whatever has become of it since. Once a tile has no
  generation in work or left to build and no file is still to be taken in, each
  of its images whose search has its packets, or that is not searched, and whose
  official difference is against another reference than the tile's, gets a
  difference against that one (``purpose`` ``history``), which replaces its
  ``diffimages`` and ``sources`` bindings and makes no packets; with
  ``history_needs_another_pass``, only where that reference holds a frame of a
  pass other than the image's own. A difference the stage refused because its
  reference covers too little of the frame (:func:`coverage_refused`) is no
  failure and holds nothing: it is not planned again against that reference, a
  search so refused leaves its image not searched, and a history so refused
  leaves the image as it was. Waiting for the packets keeps a packet job from
  meeting two differences of its own image. The
  order is another: psf, intake, search, packet, reference, history.
- The replay: with ``[reference.generations] replay_step_days`` above 0, such a
  pass plans its references, differences and packets from the selected rows
  taken before the run's clock and no others, and at that clock in place of the
  time now. The clock stands at the end of a step, the steps being spans of
  that many days from the run's earliest row. It moves to the end of the next
  step that holds a row, in the same pass and as often as it can, when there is
  nothing to plan where it stands, no job of the run is in work and no file of
  the selection is still to be taken in; with no later row, or where the next
  step has not ended yet, it moves to the time now, and stays from the first
  reference or difference it plans there. Behind the time
  now no reference is planned while a search or a packet is to be made or in
  work, as an arrival's are made before its pass can close. A failed job
  holds its own work and not the clock. Until the first intakes are all in
  there is no clock and nothing but ``psf`` and ``intake`` jobs is planned,
  since a file's time is known only once it is taken in. The clock is kept in
  the jobs: each one planned behind the time now carries it in its scope, and a
  pass starts from the latest the run's jobs carry
  (:func:`rapidpipe.foundation.generations.recorded_clock`). The pass's
  ``replay`` says where it stands.
- A label's injected side, which follows its delivered side, keeps a clock of
  its own by the same rule, on the delivered side's steps, so that it makes its
  searches, packets, references and history in the delivered side's order: a
  packet set reads the earlier images' differences as they stand, and would
  otherwise read another than its twin did. Its clock moves only as far as the
  delivered side's stands on the same sky, and it builds each generation at the
  clock the delivered side built it at. A copy taken in after its step was
  worked is planned where the clock stands, in no order, as a file taken in
  late is on the delivered side. Following a delivered side that replays
  nothing, it keeps none.
- With ``[reference.generations] replay_areas`` the replay keeps a clock for
  each sky area (:func:`sky_areas`): tiles, of every filter together, of which
  no job on one reads anything of another area. The rule above is then each
  area's: it moves when nothing of the area is to plan, put off or in work,
  whatever another area has, and its clock is read back from the jobs on its
  tiles. The steps stay the run's, and a job on no area's tile (a ``psf`` or an
  ``intake``) and a file still to be taken in hold every clock. The order holds
  for a selection that is whole before the clocks start. A file taken in later
  is not replayed in order, as under one clock; where it joins two areas, the
  joined area stands at the later of their clocks, and the rows of the other
  behind that are planned there together, in no order.
- ``packet``: a job per official source set of a selected key with no
  official packet set and no packet job of this run pending or failed,
  naming the reference, the dataset's catalogs whose ``[packet] <name>_match``
  is on (``gaia``, ``ned``, ``lvs``; a missing one is a usage error), the science PSF and the
  source set; it reads the object catalog and the forced window as they
  stand at its read (``rapidpipe.stages.packet``).

A pass sends nothing to Kafka and does not wait for a send: each packet
job sends its own set as its last act, and the recovery sweep for a set
whose job died before its acknowledgements is ``rapidpipe publish --run``,
run beside the loop as its own process
(:mod:`rapidpipe.foundation.publish_kafka` says why).
"""

from __future__ import annotations

import contextlib
import dataclasses
import functools
import re
import threading
import time
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Collection, Iterable, Iterator, Mapping

import psycopg2.extras

from rapidpipe.foundation import attempts, generations
from rapidpipe.foundation.official import NotFound
from rapidpipe.products import coverage
from rapidpipe.products.filters import RAPID_TO_ROMAN_FILTER_NAMES, rapid_filter_name, refimage_psf_set
from rapidpipe.products.spatial import field_neighbours
from rapidpipe.products.storage import split_source_root

#: A SOC L2 stem, the fields the selection reads (the intake stage parses all of them).
STEM = re.compile(r"r(?P<program>\d{5})(?P<plan>\d{2})(?P<pass>\d{3})\d{3}(?P<observation>\d{3})(?P<visit>\d{3})"
                  r"_(?P<exposure>\d{4})_wfi(?P<sca>\d{2})_(?P<filter>f\d{3})$")
#: Any key under the source root that begins with a stem.
KEY = re.compile(STEM.pattern.removesuffix("$"))
SUFFIX = "_cal.asdf"
#: An OpenUniverse ``simple_model`` stem (the intake parses it, ``rapidpipe.science.intake_openuniverse``):
#: the filter in the RAPID spelling, the observing sequence's row and the SCA.
OU_STEM = re.compile(r"roman_(?:tds|was)_(?P<filter>[A-Z]\d{3})_(?P<pointing>\d+)_wfi(?P<sca>\d{2})$")
OU_SUFFIX = "_simple.asdf"
#: The ``[intake] reader`` whose stems are :data:`OU_STEM`'s.
OPENUNIVERSE = "openuniverse"
#: A RimTimSim lite stem (``rapidpipe.science.intake_rimtimsim``): the filter, the SCA and GBTDS's
#: exposure number.
RTS_STEM = re.compile(r"rimtimsim_WFI_(?P<filter>F\d{3})_SCA(?P<sca>\d{2})_(?P<exposure>\d{9})_lite$")
RTS_SUFFIX = ".fits.gz"
#: The ``[intake] reader`` whose stems are :data:`RTS_STEM`'s; every other is the SOC's.
RIMTIMSIM = "rimtimsim"
#: The ``[intake] reader`` of the socsims lite files: SOC stems, :data:`LITE_SUFFIX`.
SOCSIMS_LITE = "socsims-lite"
LITE_SUFFIX = "_cal_lite.fits.gz"
#: The readers whose data have no passes: a pointing is one integer.
PASSLESS = (OPENUNIVERSE, RIMTIMSIM)
PENDING = ("launched", "running")

#: ``[batch] max_differences_in_flight`` for a run whose settings lack the key (a run's settings
#: are frozen at ``run create``, so one may have been stored without it); the shipped
#: setting's value, its measurement in base.toml's comment.
DIFFERENCES_IN_FLIGHT = 500
#: Batch's job states before it ends one (``SUCCEEDED`` and ``FAILED`` end it).
BATCH_ACTIVE = ("SUBMITTED", "PENDING", "RUNNABLE", "STARTING", "RUNNING")
STAGES = ("psf", "intake", "reference", "difference", "packet")
#: The order a pass submits in under ``[reference.generations] rule = "doubling"``, a difference by its
#: purpose, and so what a cap leaves out first: a search and its packets go before the next generation,
#: and the history after everything.
DOUBLING_ORDER = ("psf", "intake", generations.SEARCH, "packet", "reference", generations.HISTORY)
#: The start of the ``refusal`` of a job shown never to have run: its row was made and its launcher
#: died before anything was started (``rapidpipe.vpo.products`` finds and marks them). Nothing ran, so
#: :func:`plan` plans its work again.
NEVER_SUBMITTED = "NeverSubmitted: "
#: A reference job's refusal for want of coverage, as the reference stage raises it and the job's row
#: records it, the one failure more frames can cure; and a difference's, as the difference stage raises it.
COVERAGE_REFUSAL = re.compile(r"CommandExit: (?:estimated|measured) coverage [\d.]+ < ")


def never_submitted(job: Mapping[str, Any]) -> bool:
    """Whether a job's row is one marked :data:`NEVER_SUBMITTED`."""
    return job["state"] == "failed" and (job.get("refusal") or "").startswith(NEVER_SUBMITTED)


def coverage_refused(job: Mapping[str, Any], stage: str = "reference") -> bool:
    """Whether a job is a reference that failed for want of coverage (:data:`COVERAGE_REFUSAL`), or with ``stage``
    ``"difference"`` a difference whose reference covers too little of its frame."""
    return (job["stage"] == stage and job["state"] == "failed"
            and COVERAGE_REFUSAL.match(job.get("refusal") or "") is not None)


@dataclasses.dataclass(frozen=True)
class Selection:
    """Filters (``F146``), SCAs, pointings (``(visit, exposure)``, or the observing sequence's row for
    :data:`OPENUNIVERSE`) and the survey's passes, ``None`` for all of any of them; ``reader``
    the run's ``[intake] reader``; ``exposures`` prefixes of the exposure's name (:func:`stem_ids`), a
    stem or row admitted when its name starts with any, ``None`` for all; ``programs`` the program
    numbers, ``None`` for all; ``fixed_program`` the run's ``[intake] program_id`` when its dataset
    sets one, every stem's program then, ``None`` when unset; ``stems`` the named stems, ``None``
    for all, with ``stem_keys`` their ``(exposure name, sca, filter)``, which select their official
    rows too; ``mjd`` an ``(lo, hi)`` window of the official rows' ``mjdobs``, ``None`` for all,
    ``hi`` excluded when ``mjd_hi_exclusive`` (a window given as dates)."""

    filters: frozenset[str] | None
    scas: frozenset[int] | None
    pointings: frozenset | None
    passes: frozenset[int] | None = None
    reader: str = "soc-l2"
    exposures: tuple[str, ...] | None = None
    programs: frozenset[int] | None = None
    fixed_program: int | None = None
    stems: frozenset[str] | None = None
    stem_keys: frozenset[tuple[int, int, str]] | None = None
    mjd: tuple[float, float] | None = None
    mjd_hi_exclusive: bool = False

    @classmethod
    def parse(cls, filters: str = "all", scas: str = "all", pointings: str = "all", passes: str = "all",
              reader: str = "soc-l2", exposures: str = "all", programs: str = "all",
              fixed_program: int | str = "", stems: str | Iterable[str] = "all", mjd: str = "all",
              mjd_hi_exclusive: bool = False) -> "Selection":
        """A selection from the ``loop`` verb's terms, each comma-separated or ``all``.

        Parameters
        ----------
        filters, scas, pointings, passes, exposures : str
            The verb's ``--filters``, ``--scas``, ``--pointings``, ``--passes`` and ``--exposures``.
        reader : str
            The run's ``[intake] reader``.
        programs : str
            The verb's ``--programs``: program numbers, e.g. ``1049,1018`` or ``-2``, or ``all``.
        fixed_program : int or str
            The run's ``[intake] program_id``; ``""`` means unset, each stem's own program.
        stems : str or iterable of str
            The verb's ``--stems``: stems comma-separated, or already split, or ``all``.
        mjd : str
            The verb's ``--mjd``, ``LO-HI``, or ``all``; ``--dates`` arrives converted, with
            ``mjd_hi_exclusive`` true (the window ends at the day after the last date).

        Returns
        -------
        Selection
            The parsed selection; ``ValueError`` names the term and its text when it is
            malformed, a stem of another reader or no reader, or a window whose low end is
            above its high end.
        """
        def numbers(term: str, text: str, convert=int) -> frozenset | None:
            if text == "all":
                return None
            try:
                return frozenset(convert(part) for part in text.split(","))
            except ValueError as exc:
                raise ValueError(f"--{term} {text}: {exc}") from exc

        def pointing(part: str) -> tuple[int, int]:
            visit, sep, exposure = part.partition("_")
            if not sep:
                raise ValueError(f"{part!r} is not VVV_EEEE")
            return int(visit), int(exposure)

        prefixes = None
        if exposures != "all":
            prefixes = tuple(sorted({p.strip() for p in exposures.split(",") if p.strip()}))
            if not prefixes:
                raise ValueError(f"--exposures {exposures!r}: no name prefix")
        if reader in PASSLESS:
            if passes != "all":
                raise ValueError(f"a {reader} selection has no passes: select its pointings")
            points = numbers("pointings", pointings)
        else:
            points = numbers("pointings", pointings, pointing)
        named = keys = None
        if stems != "all":
            named = frozenset(s.strip() for s in (stems.split(",") if isinstance(stems, str) else stems)
                              if s.strip())
            wanted = reader if reader in PASSLESS else "soc-l2"
            ids = {s: stem_ids(s) for s in named}
            bad = sorted(s for s, i in ids.items() if i is None or i["reader"] != wanted)
            if bad:
                raise ValueError(f"--stems: not a {wanted} stem: {', '.join(bad)}")
            keys = frozenset((i["name"], i["sca"], i["filter"]) for i in ids.values())
        window = None
        if mjd != "all":
            lo, _, hi = mjd.partition("-")
            try:
                window = (float(lo), float(hi))
            except ValueError as exc:
                raise ValueError(f"--mjd {mjd}: expected LO-HI: {exc}") from exc
            if window[0] > window[1]:
                raise ValueError(f"--mjd {mjd}: the window's low end is above its high end")
        return cls(None if filters == "all" else frozenset(f.strip().upper() for f in filters.split(",")),
                   numbers("scas", scas), points, numbers("passes", passes), reader, prefixes,
                   numbers("programs", programs),
                   None if fixed_program == "" else int(fixed_program), named, keys, window, mjd_hi_exclusive)

    def admitted_by_term(self, stems: Iterable[str]) -> tuple[int, dict[str, int]]:
        """How many of ``stems`` each file-bounding term admits by itself, to name the one that admits none.

        Parameters
        ----------
        stems : iterable of str
            Every stem under the source root, of any filter.

        Returns
        -------
        tuple of (int, dict)
            The stems the run's reader reads at all, and, for each of ``filters``, ``scas``,
            ``pointings``, ``passes``, ``exposures``, ``programs`` and ``stems`` that is set, the
            count that term alone admits. The MJD window bounds rows, not files, and is not a term here.
        """
        stems = list(stems)
        alone = Selection(None, None, None, reader=self.reader, fixed_program=self.fixed_program)

        def count(selection: "Selection") -> int:
            return sum(selection.admits_stem(s) is not None for s in stems)

        terms = ("filters", "scas", "pointings", "passes", "exposures", "programs", "stems")
        return count(alone), {term: count(dataclasses.replace(alone, **{term: getattr(self, term)}))
                              for term in terms if getattr(self, term) is not None}

    def admits_name(self, name: str) -> bool:
        """Whether an exposure's name is selected: it starts with one of ``exposures``, or there are none."""
        return self.exposures is None or name.startswith(self.exposures)

    def admits_filter(self, name: str) -> bool:
        """Whether a filter, by its pipeline name (``F146``), is selected."""
        return self.filters is None or name.upper() in self.filters

    def admits_sca(self, sca: int) -> bool:
        return self.scas is None or sca in self.scas

    def admits_mjd(self, mjdobs: float | None) -> bool:
        """Whether an official row's ``mjdobs`` is in the window; no window admits every row."""
        if self.mjd is None:
            return True
        lo, hi = self.mjd
        return mjdobs is not None and lo <= mjdobs and (mjdobs < hi if self.mjd_hi_exclusive else mjdobs <= hi)

    def admits_stem(self, stem: str) -> dict | None:
        """The stem's SCA, filter and exposure name when the selection admits it, else ``None``."""
        ids = stem_ids(stem)
        if ids is None or ids["reader"] != (self.reader if self.reader in PASSLESS else "soc-l2"):
            return None
        if not self.admits_sca(ids["sca"]) or not self.admits_filter(ids["filter"]):
            return None
        if self.pointings is not None and ids["pointing"] not in self.pointings:
            return None
        if self.passes is not None and ids["pass"] not in self.passes:
            return None
        if not self.admits_name(ids["name"]):
            return None
        if self.programs is not None and self.stem_program(ids) not in self.programs:
            return None
        if self.stems is not None and stem not in self.stems:
            return None
        return {"sca": ids["sca"], "filter": ids["filter"], "name": ids["name"]}

    def stem_program(self, ids: dict) -> int | None:
        """The program intake writes for a stem: the fixed program when the run sets one, else the stem's own.

        Parameters
        ----------
        ids : dict
            :func:`stem_ids` of the stem.

        Returns
        -------
        int or None
            The program number; ``None`` for a stem with no program and no fixed program.
        """
        return self.fixed_program if self.fixed_program is not None else ids["program"]

    def admits_row(self, stem: str | None, sca: int, fid: int, fids: set[int],
                   program: int | None = None, mjdobs: float | None = None) -> bool:
        """Whether an official L2 row is selected.

        ``stem`` is the file the row's intake job read (``jobs.scope ->> 'file'``, the snapshot's
        ``stem``), whose terms give the pass, the pointing and the exposure name; ``None`` for an
        imported row, which is admitted only when no pass, pointing, exposure or stem term is set.
        ``fids`` are the selected filters' fids; ``program`` is the row's official ``exposures``
        row's ``program_id``, ``None`` when the exposure has none, which a program selection never
        admits; ``mjdobs`` is the row's, for the window. With ``stems``, the row is selected when
        its exposure name, SCA and filter are a named stem's. The row's ``expid`` is not read: it
        carries no meaning."""
        if not self.admits_sca(sca) or fid not in fids:
            return False
        if self.programs is not None and program not in self.programs:
            return False
        if not self.admits_mjd(mjdobs):
            return False
        ids = stem_ids(stem) if stem else None
        if ids is None:
            return (self.pointings is None and self.passes is None and self.exposures is None
                    and self.stem_keys is None)
        if self.stem_keys is not None and (ids["name"], ids["sca"], ids["filter"]) not in self.stem_keys:
            return False
        if self.pointings is not None and ids["pointing"] not in self.pointings:
            return False
        if self.passes is not None and ids["pass"] not in self.passes:
            return False
        return self.admits_name(ids["name"])

    def summary(self) -> dict:
        points = "all" if self.pointings is None else sorted(self.pointings)
        if self.reader not in PASSLESS and points != "all":
            points = [f"{v:03d}_{e:04d}" for v, e in points]
        return {"filters": "all" if self.filters is None else sorted(self.filters),
                "scas": "all" if self.scas is None else sorted(self.scas), "pointings": points,
                "passes": "all" if self.passes is None else sorted(self.passes),
                "exposures": "all" if self.exposures is None else list(self.exposures),
                "programs": "all" if self.programs is None else sorted(self.programs),
                "stems": "all" if self.stems is None else sorted(self.stems),
                "mjd": "all" if self.mjd is None else
                       f"{self.mjd[0]}-{self.mjd[1]}" + ("(excluded)" if self.mjd_hi_exclusive else "")}


def stem_ids(stem: str) -> dict | None:
    """A SOC, OpenUniverse or RimTimSim stem's ``reader``, ``sca``, ``filter`` (the pipeline's name,
    ``F158``), ``name``, ``pointing``, ``pass``, execution ``plan`` and ``program`` (all three
    ``None`` but for the SOC's); ``None`` for any other name.

    The ``name`` is the producer's own name for the exposure: the stem with its detector and its
    file-kind suffix removed, the same for every SCA of an exposure and different for any two
    exposures. A SOC stem's is the stem up to and including its exposure number, so it holds the
    program, plan, pass, segment, observation, visit and exposure
    (``r0034201001001004001_0001_wfi08_f146`` is ``r0034201001001004001_0001``); an OpenUniverse
    stem's keeps the survey, the filter and the observing sequence's row (``roman_tds_H158_1012``);
    a RimTimSim stem's the filter and GBTDS's exposure number (``rimtimsim_WFI_F213_000000411``).
    ``exposure_ids`` keys an exposure's ``expid`` by it (:func:`exposure_ids`), so a change in a
    producer's naming touches that reader's branch here and no key.
    """
    if m := STEM.match(stem):
        return {"reader": "soc-l2", "sca": int(m["sca"]), "filter": m["filter"].upper(),
                "name": stem[: m.end("exposure")], "pointing": (int(m["visit"]), int(m["exposure"])),
                "pass": int(m["pass"]), "plan": int(m["plan"]), "program": int(m["program"])}
    if m := OU_STEM.match(stem):
        return {"reader": OPENUNIVERSE, "sca": int(m["sca"]),
                "filter": RAPID_TO_ROMAN_FILTER_NAMES.get(m["filter"], m["filter"]),
                "name": stem[: m.end("pointing")], "pointing": int(m["pointing"]), "pass": None,
                "plan": None, "program": None}
    if m := RTS_STEM.match(stem):
        return {"reader": RIMTIMSIM, "sca": int(m["sca"]), "filter": m["filter"],
                "name": f"rimtimsim_WFI_{m['filter']}_{m['exposure']}", "pointing": int(m["exposure"]),
                "pass": None, "plan": None, "program": None}
    return None


def row_passes(rows: Mapping[tuple[int, int, int], Mapping[str, Any]]) -> dict[tuple[int, int, int], generations.PassId]:
    """Each official L2 row's survey pass, by the stem its intake read.

    Parameters
    ----------
    rows : mapping
        L2 key to the snapshot's row.

    Returns
    -------
    dict
        L2 key to ``(program, plan, pass)``, the stem's own; ``ValueError`` names a row whose stem
        has no pass, or that has no stem (an import's).
    """
    found = {}
    for key, row in rows.items():
        ids = stem_ids(row.get("stem") or "")
        if ids is None or ids["pass"] is None:
            raise ValueError(f"L2 row expid {key[0]} sca {key[1]} fid {key[2]} (stem {row.get('stem')!r}) names no"
                             f" pass, which [reference.generations] rule {generations.DOUBLING!r} needs")
        found[key] = (ids["program"], ids["plan"], ids["pass"])
    return found


def exposure_ids(conn, dataset: str, names: Iterable[str]) -> dict[str, int]:
    """The ``exposure_ids`` id of each name in ``dataset``, assigned where the table holds none.

    One operation of two SQL commands under ``READ COMMITTED``, committed
    before it returns: ``INSERT ... ON CONFLICT (dataset, name) DO NOTHING``
    for every name the table does not already hold for the dataset, then a
    ``SELECT`` of the names' rows. A name already held is left out of the
    insert because PostgreSQL takes the identity's next value before it finds
    the conflict, so offering it would consume an id for nothing on every
    pass. Two resolutions of
    one name at once agree: the second's insert waits on the first's
    uncommitted row and then does nothing, and its select, a new snapshot,
    reads the row the first committed. Never one statement that inserts and
    returns: a conflicting row not yet visible to that statement's snapshot
    returns nothing. The pass calls this before it plans, so every intake it
    submits carries an id the intake's own check, on another connection,
    will find.

    Parameters
    ----------
    conn
        A connection; the transaction is committed, or rolled back and the error raised.
    dataset : str
        The dataset the names belong to.
    names : iterable of str
        The producer's names (:func:`stem_ids`); duplicates are resolved once.

    Returns
    -------
    dict
        Name to ``expid``, every name present.
    """
    wanted = sorted(set(names))
    if not wanted:
        return {}
    try:
        with conn.cursor() as cur:
            cur.execute("INSERT INTO exposure_ids (dataset, name)"
                        " SELECT %s, n FROM unnest(%s::text[]) AS n"
                        " WHERE NOT EXISTS (SELECT 1 FROM exposure_ids e WHERE e.dataset = %s AND e.name = n)"
                        " ON CONFLICT (dataset, name) DO NOTHING", (dataset, wanted, dataset))
            cur.execute("SELECT name, expid FROM exposure_ids WHERE dataset = %s AND name = ANY(%s)",
                        (dataset, wanted))
            found = {name: int(expid) for name, expid in cur.fetchall()}
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return found


def known_exposure_ids(conn, dataset: str, names: Iterable[str]) -> dict[str, int | None]:
    """The ``exposure_ids`` id of each name in ``dataset`` as the table stands, ``None`` where it
    holds none: one ``SELECT``, nothing assigned and nothing written (a dry run's lookup).

    Parameters
    ----------
    conn
        A connection; its read transaction is ended before the return.
    dataset : str
        The dataset the names belong to.
    names : iterable of str
        The producer's names (:func:`stem_ids`).

    Returns
    -------
    dict
        Name to ``expid`` or ``None``, every name present.
    """
    wanted = sorted(set(names))
    found: dict[str, int | None] = dict.fromkeys(wanted)
    if wanted:
        with conn.cursor() as cur:
            cur.execute("SELECT name, expid FROM exposure_ids WHERE dataset = %s AND name = ANY(%s)",
                        (dataset, wanted))
            found.update((name, int(expid)) for name, expid in cur.fetchall())
        conn.rollback()
    return found


def _new_names(snap: "Snapshot", stems: Iterable[str], selection: Selection) -> list[str]:
    """The exposure names of the listing's admitted stems that no published intake holds: the
    names a pass resolves before it plans."""
    return [a["name"] for s in stems if s not in snap.published_stems
            if (a := selection.admits_stem(s)) is not None]


def list_stems(client: Any, source_root: str, selection: Selection) -> list[str]:
    """Every ``_cal.asdf`` stem (``_cal_lite.fits.gz``, :data:`SOCSIMS_LITE`) under ``source_root`` (``s3://bucket/prefix/``) in an observation of a
    selected filter.

    An observation (``r<program><plan><pass><segment><observation>``, the
    stem's first 17 characters) is one filter, and its number differs by
    pass, so the observations are found from the listing itself: one
    one-key request per observation, each starting after the last one's
    prefix, reads its first key's filter. Each selected observation's prefix
    is then listed through the paginator; nothing outside them is listed.

    For :data:`OPENUNIVERSE`, each selected filter's prefix (``<root>H158/``) is
    listed through the paginator and its ``_simple.asdf`` stems kept. For
    :data:`RIMTIMSIM` (one flat prefix of 263 files) the root is listed through
    the paginator and the selected filters' lite stems kept. A root of any
    other form is refused with ``ValueError`` (:func:`~rapidpipe.products.storage.split_source_root`).
    """
    bucket, root = split_source_root(source_root)
    if selection.reader == RIMTIMSIM:
        found = []
        for page in client.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=root):
            for item in page.get("Contents", []):
                name = item["Key"][len(root):]
                if (name.endswith(RTS_SUFFIX) and (m := RTS_STEM.match(name.removesuffix(RTS_SUFFIX)))
                        and selection.admits_filter(m["filter"])):
                    found.append(name.removesuffix(RTS_SUFFIX))
        return found
    if selection.reader == OPENUNIVERSE:
        found = []
        prefixes = ([root] if selection.filters is None else
                    [root + rapid_filter_name(band) + "/" for band in sorted(selection.filters)])
        for prefix in prefixes:                 # every filter's prefix at once when none is selected
            for page in client.get_paginator("list_objects_v2").paginate(Bucket=bucket, Prefix=prefix):
                for item in page.get("Contents", []):
                    name = item["Key"].rsplit("/", 1)[-1]
                    if name.endswith(OU_SUFFIX):
                        found.append(name[: -len(OU_SUFFIX)])
        return found
    observations, after = [], root
    while first := client.list_objects_v2(Bucket=bucket, Prefix=root, StartAfter=after,
                                          MaxKeys=1).get("Contents"):
        name = first[0]["Key"][len(root):]
        m = KEY.match(name)
        if m is None:
            after = first[0]["Key"]
            continue
        observation = name[: m.end("observation")]
        after = root + observation + "~"          # past every key of the observation
        if selection.admits_filter(m["filter"]):
            observations.append(observation)
    stems = []
    suffix = LITE_SUFFIX if selection.reader == SOCSIMS_LITE else SUFFIX
    for observation in observations:
        for page in client.get_paginator("list_objects_v2").paginate(Bucket=bucket,
                                                                     Prefix=root + observation):
            for item in page.get("Contents", []):
                name = item["Key"].rsplit("/", 1)[-1]
                if name.endswith(suffix):
                    stems.append(name[: -len(suffix)])
    return stems


@dataclasses.dataclass
class Snapshot:
    """What one pass reads from the tables, every row of the run's dataset.

    Keys are tuples: an L2 key is ``(expid, sca, fid)``, a reference key
    ``(field, fid)``. ``jobs`` are this run's jobs of the loop's stages:
    dicts with ``id``, ``stage``, ``state``, ``scope`` and ``refusal``; an
    unpublished intake's has ``claims``, whether it expects its exposure's
    ``exposures`` row, and a reference refused for its coverage
    (:func:`coverage_refused`) has ``frames``, the ``(expid, sca)`` it was given.
    ``generations``, ``differences`` and ``against`` are empty but under ``[reference.generations] rule =
    "doubling"``.
    """

    dataset: str
    survey: str
    settings: dict
    fids: dict[str, int]
    published_stems: set[str]
    jobs: list[dict]
    psfs: dict[tuple[int, int, str, str | None], tuple[int, int]]  # (fid, sca, kind, psf_set) -> (job, binding)
    exposures: set[int]                                          # expids with an open binding
    l2: dict[tuple[int, int, int], dict]                         # key -> {field, overlapfields, mjdobs, job, stem, program, ra0, dec0, corners}
    refs: dict[tuple[int, int], int]                             # (field, fid) -> job
    diffs: dict[tuple[int, int, int], int]                       # key -> difference job
    sources: dict[tuple[int, int, int], int]                     # key -> source set job
    packets: dict[tuple[int, int, int], int]                     # key -> packet set job
    catalogs: dict[str, dict]                                    # name -> the dataset's {"key", "job"}
    # (field, fid) -> its generations in job order: every reference of the dataset built as one that is or
    # was official, and this run's refused for their coverage.
    generations: dict[tuple[int, int], list[generations.Generation]] = dataclasses.field(default_factory=dict)
    # job -> what it was made for and against: the dataset's official differences and every one of this run's.
    differences: dict[int, generations.Difference] = dataclasses.field(default_factory=dict)
    # key -> the reference job its official difference was given, whatever made it; none for an imported one.
    against: dict[tuple[int, int, int], int] = dataclasses.field(default_factory=dict)
    ref_bindings: dict[tuple[int, int], int] = dataclasses.field(default_factory=dict)  # (field, fid) -> refs' binding
    # key -> the open binding of its diffimages and of its sources, by product.
    diff_bindings: dict[tuple[int, int, int], dict[str, int]] = dataclasses.field(default_factory=dict)
    at: float = 0.0                                              # when it was read [MJD]: the planner's clock


def _rows(cur, sql: str, params=()) -> list[dict]:
    cur.execute(sql, params)
    return [dict(r) for r in cur.fetchall()]


def _l2key(key: dict) -> tuple[int, int, int]:
    return int(key["expid"]), int(key["sca"]), int(key["fid"])


def _generations(cur, dataset: str, refused: Iterable[dict]) -> dict[tuple[int, int], list[generations.Generation]]:
    """The dataset's references built as generations that hold or held a ``refimages`` binding, with
    the run's ``refused`` reference jobs, by ``(field, fid)``, in job order."""
    rows = _rows(cur, "SELECT j.id, j.scope, bool_or(o.closed_at IS NULL) AS official FROM official o"
                      " JOIN jobs j ON j.id = o.job WHERE o.product = 'refimages' AND o.key->>'dataset' = %s"
                      " AND j.scope ? 'generation' GROUP BY j.id", (dataset,))
    frames = defaultdict(set)
    for r in (_rows(cur, "SELECT job, key FROM job_inputs WHERE job = ANY(%s) AND kind = 'input'"
                         " AND product = 'l2files'", ([r["id"] for r in rows],)) if rows else ()):
        frames[r["job"]].add((int(r["key"]["expid"]), int(r["key"]["sca"])))
    rows = [{**r, "frames": frames[r["id"]], "refused": False} for r in rows]
    rows += [{**j, "official": False, "refused": True} for j in refused]
    found = defaultdict(list)
    for r in sorted(rows, key=lambda r: r["id"]):
        if (of := generations.scope_generation(r["scope"])) is not None:
            found[int(r["scope"]["field"]), int(r["scope"]["fid"])].append(generations.Generation(
                r["id"], *of, frozenset(r["frames"]), official=r["official"], refused=r["refused"]))
    return dict(found)


def _differences(cur, jobs: Iterable[int]) -> tuple[dict[int, generations.Difference], dict[int, int]]:
    """Those of the difference ``jobs`` made under the reference rule, and the reference job each of all of
    them was given."""
    rows = _rows(cur, "SELECT j.id, j.scope, i.source_job FROM jobs j JOIN job_inputs i ON i.job = j.id"
                      " AND i.kind = 'input' AND i.product = 'refimages'"
                      " WHERE j.id = ANY(%s) AND j.stage = 'difference'", (sorted(set(jobs)),))
    return ({r["id"]: d for r in rows if (d := generations.scope_difference(r["scope"], r["source_job"])) is not None},
            {r["id"]: r["source_job"] for r in rows})


def snapshot(conn, run: int) -> Snapshot:
    """One read of the tables for one pass, in one transaction."""
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        meta = _rows(cur, "SELECT dataset, survey, settings FROM runs WHERE id = %s", (run,))
        if not meta:
            raise NotFound(f"run {run} does not exist")
        d = meta[0]["dataset"]
        fids = {r["filter"]: r["fid"] for r in _rows(cur, "SELECT fid, filter FROM filters")}
        stems = {r["file"] for r in _rows(
            cur, "SELECT scope->>'file' AS file FROM jobs WHERE stage = 'intake'"
                 " AND state = 'published' AND scope->>'dataset' = %s", (d,))}
        jobs = _rows(cur, "SELECT id, stage, state, scope, refusal FROM jobs WHERE run = %s AND stage = ANY(%s)"
                          " ORDER BY id", (run, list(STAGES)))
        intakes = [j for j in jobs if j["stage"] == "intake" and j["state"] != "published"]
        refused = {j["id"]: j for j in jobs if coverage_refused(j)}
        claiming = {r["job"] for r in _rows(
            cur, "SELECT job FROM job_inputs WHERE job = ANY(%s) AND kind = 'expects' AND product = 'exposures'",
            ([j["id"] for j in intakes],))} if intakes else set()
        for j in intakes:
            j["claims"] = j["id"] in claiming
        for j in refused.values():
            j["frames"] = set()
        for r in (_rows(cur, "SELECT job, key FROM job_inputs WHERE job = ANY(%s) AND kind = 'input'"
                             " AND product = 'l2files'", (list(refused),)) if refused else ()):
            refused[r["job"]]["frames"].add((int(r["key"]["expid"]), int(r["key"]["sca"])))
        doubling = generations.rule_of(meta[0]["settings"]) == generations.DOUBLING
        built = _generations(cur, d, refused.values()) if doubling else {}
        bound = _rows(cur, "SELECT id, product, key, job FROM official WHERE closed_at IS NULL"
                           " AND job IS NOT NULL AND key->>'dataset' = %s", (d,))
        differences, given_to = _differences(
            cur, [*(j["id"] for j in jobs if j["stage"] == "difference"),
                  *(b["job"] for b in bound if b["product"] in ("diffimages", "sources"))]) if doubling else ({}, {})
        # A row's stem is the file its intake job read (null for an imported row), which the selection
        # reads; its program is its exposure's official exposures row's, null while none is bound.
        l2 = {_l2key(r): {"field": r["field"], "overlapfields": r["overlapfields"], "mjdobs": r["mjdobs"],
                          "job": r["job"], "stem": r["stem"], "program": r["program_id"], "ra0": r["ra0"],
                          "dec0": r["dec0"],
                          "corners": ([r[f"ra{i}"] for i in range(1, 5)], [r[f"dec{i}"] for i in range(1, 5)])}
              for r in _rows(cur, "SELECT l.expid, l.sca, l.fid, l.field, l.overlapfields, l.mjdobs, l.job,"
                                  " l.ra0, l.dec0, l.ra1, l.dec1, l.ra2, l.dec2, l.ra3, l.dec3, l.ra4, l.dec4,"
                                  " ij.scope->>'file' AS stem, e.program_id"
                                  " FROM l2files_official l JOIN jobs ij ON ij.id = l.job"
                                  " LEFT JOIN exposures_official e"
                                  " ON e.dataset = l.dataset AND e.expid = l.expid WHERE l.dataset = %s", (d,))}
    conn.commit()
    by = defaultdict(list)
    for b in bound:
        by[b["product"]].append(b)
    catalogs: dict[str, dict] = {}
    for b in by["catalogs"]:
        name = b["key"].get("name")
        if name in catalogs:
            raise NotFound(f"dataset {d} has two official catalogs named {name!r}; the loop names one per name")
        catalogs[name] = {"key": b["key"], "job": b["job"]}
    diff_bindings: dict[tuple[int, int, int], dict[str, int]] = defaultdict(dict)
    for b in (*by["diffimages"], *by["sources"]):
        diff_bindings[_l2key(b["key"])][b["product"]] = b["id"]
    return Snapshot(
        dataset=d, survey=meta[0]["survey"], settings=meta[0]["settings"], fids=fids,
        published_stems=stems, jobs=jobs,
        psfs={(int(b["key"]["fid"]), int(b["key"]["sca"]), b["key"]["kind"], b["key"].get("psf_set")):
              (b["job"], b["id"]) for b in by["psfs"]},
        exposures={int(b["key"]["expid"]) for b in by["exposures"]},
        l2=l2,
        refs={(int(b["key"]["field"]), int(b["key"]["fid"])): b["job"] for b in by["refimages"]},
        diffs={_l2key(b["key"]): b["job"] for b in by["diffimages"]},
        sources={_l2key(b["key"]): b["job"] for b in by["sources"]},
        packets={_l2key(b["key"]): b["job"] for b in by["packets"]},
        catalogs=catalogs, generations=built, differences=differences,
        against={_l2key(b["key"]): given_to[b["job"]] for b in by["diffimages"] if b["job"] in given_to},
        ref_bindings={(int(b["key"]["field"]), int(b["key"]["fid"])): b["id"] for b in by["refimages"]},
        diff_bindings=dict(diff_bindings),
        at=time.time() / 86400 + 40587)                          # the Unix epoch is MJD 40587


#: The Batch job name's suffix of the loop's one automatic rerun of a job (``launch.submit``'s
#: ``name_suffix``): a job whose rerun's container died too stays ``failed``.
RERUN_SUFFIX = "-rerun"


def _queue_name(described: dict) -> str:
    """The job queue's name from Batch's description (``jobQueue`` is an ARN, ``.../job-queue/<name>``)."""
    return described.get("jobQueue", "").rsplit("/", 1)[-1]


def _iso(ms: int | None) -> str | None:
    """Batch's epoch milliseconds as an ISO 8601 UTC string."""
    if not ms:
        return None
    return time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(ms / 1000))


def median_seconds(conn, run: int) -> dict[str, float]:
    """Per stage, the median ``container_seconds`` of ``job_metrics`` over the run's survey."""
    with conn.cursor() as cur:
        cur.execute("SELECT stage, percentile_cont(0.5) WITHIN GROUP (ORDER BY value) FROM job_metrics"
                    " WHERE metric = 'container_seconds' AND survey = (SELECT survey FROM runs WHERE id = %s)"
                    " GROUP BY stage", (run,))
        found = {stage: float(m) for stage, m in cur.fetchall()}
    conn.commit()
    return found


def reconcile(conn, run: int, client: Any, spot: dict | None = None,
              medians: dict[str, float] | None = None, clock: Callable[[], float] = time.time) -> dict:
    """Read Batch for the run's unpublished jobs with a ``batch_job_id``; mark the dead ``failed``.

    Returns ``{"described", "ended", "retrying", "rerun", "hedged", "reclaims", "seconds"}``:
    ``ended`` the rows this call marked ``failed`` (``job``, ``stage``,
    ``reason``), ``retrying`` the ids of ``failed`` rows whose Batch job has
    not ended, ``rerun`` the ``failed`` rows whose container died without
    ``job run`` recording it (the reason Batch's, as ``ended`` records it,
    not the code's) on a first submission, not on a rerun
    (:data:`RERUN_SUFFIX`): each is owed the loop's one automatic rerun. A
    job without a Batch id (a local one), or one Batch no longer describes,
    is left alone. Every ended Batch job's stop is added to its
    submission's record (``rapidpipe.foundation.attempts``).

    With ``spot`` (the run's ``[batch.spot]``), a first submission on its
    queue that ended unpublished is owed the rerun whatever the reason, save a
    refusal for coverage (:data:`COVERAGE_REFUSAL`), which it would meet again, and
    with ``medians`` (:func:`median_seconds`) a Spot job past ``hedge_factor``
    times its stage's median since its submission (not started) or its start
    is terminated and owed it too, listed under ``hedged``; ``reclaims``
    counts this call's Spot jobs ended by a reclaim.
    """
    started = time.monotonic()
    with conn.cursor() as cur:
        cur.execute("SELECT id, stage, state, batch_job_id, refusal FROM jobs WHERE run = %s"
                    " AND state <> 'published' ORDER BY id", (run,))
        rows = [r for r in cur.fetchall() if r[3]]
    conn.commit()
    ids = [r[3] for r in rows]
    batch = {}
    for i in range(0, len(ids), 100):
        batch.update((b["jobId"], b) for b in client.describe_jobs(jobs=ids[i:i + 100])["jobs"])
    spot_queue = (spot or {}).get("queue")
    factor = (spot or {}).get("hedge_factor")
    ended, retrying, rerun, hedged, reclaims = [], [], [], [], 0
    for job, stage, state, batch_id, refusal in rows:
        described = batch.get(batch_id)
        if described is None:
            continue
        status = described["status"]
        first = not described.get("jobName", "").endswith(RERUN_SUFFIX)
        on_spot = bool(spot_queue) and _queue_name(described) == spot_queue and first
        if status in BATCH_ACTIVE:
            if state == "failed":
                retrying.append(job)
            elif on_spot and factor and medians and stage in medians and state in PENDING:
                since = described.get("startedAt") or described.get("createdAt")
                waited = clock() - since / 1000 if since else 0.0
                if waited > float(factor) * medians[stage]:
                    reason = (f"hedge: {'running' if described.get('startedAt') else 'not started'}"
                              f" {waited:.0f} s, over {factor} x the {stage} median {medians[stage]:.0f} s")
                    client.terminate_job(jobId=batch_id, reason=reason[:250])
                    with conn.cursor() as cur:
                        attempts.record(cur, job, batch_id, {"hedged": attempts.now(), "status_reason": reason})
                    conn.commit()
                    hedged.append({"job": job, "stage": stage, "reason": reason})
                    rerun.append({"job": job, "stage": stage, "reason": reason})
            continue
        reason = f"Batch {status}: {described.get('statusReason', '')}".strip()
        exit_code = described.get("container", {}).get("exitCode")
        with conn.cursor() as cur:
            attempts.record(cur, job, batch_id, {
                "stopped": _iso(described.get("stoppedAt")), "status": status,
                "status_reason": described.get("statusReason"), "exit_code": exit_code})
        conn.commit()
        if on_spot and (described.get("statusReason") or "").startswith(attempts.RECLAIM):
            reclaims += 1
        if state in PENDING:
            with conn.cursor() as cur:
                cur.execute("UPDATE jobs SET state = 'failed', ended = now(), exit_code = %s,"
                            " refusal = %s WHERE id = %s AND state IN ('launched', 'running')",
                            (exit_code, reason, job))
                if cur.rowcount:
                    ended.append({"job": job, "stage": stage, "reason": reason})
                    state, refusal = "failed", reason
            conn.commit()
        answered = COVERAGE_REFUSAL.match(refusal or "") is not None
        if state == "failed" and first and (on_spot and not answered or (refusal or "").startswith("Batch ")):
            rerun.append({"job": job, "stage": stage, "reason": refusal})
    return {"described": len(batch), "ended": ended, "retrying": retrying, "rerun": rerun,
            "hedged": hedged, "reclaims": reclaims, "seconds": round(time.monotonic() - started, 2)}


def assign_queues(submissions: list[dict], spot: dict | None, put_off: Mapping[str, int] | None = None) -> None:
    """Name the Spot queue on each submission (``"queue"``) while more than the run's ``backlog`` of its
    stage's submissions remain to be made, itself and those the pass has ``put_off`` (by stage, for want of
    room) included; the rest name none (the prompt queue). Without the ones put off, a lane far behind whose
    room is full would be refilled a few jobs a pass, none of them on Spot. Nothing without a
    ``[batch.spot]`` queue."""
    if not spot:
        return
    backlog = int(spot.get("backlog", 0))
    left = defaultdict(int, put_off or {})
    for item in submissions:
        left[item["stage"]] += 1
    for item in submissions:
        if left[item["stage"]] > backlog:
            item["queue"] = spot["queue"]
        left[item["stage"]] -= 1


def _fid(band: str, fids: dict[str, int]) -> int:
    """The filters table's fid for a Roman filter name: ``F146`` is the table's ``W146``."""
    for name, fid in fids.items():
        if name[1:] == band[1:]:
            return fid
    known = ", ".join(sorted("F" + name[1:] for name in fids))
    raise NotFound(f"no filters row for {band}; the filters table holds {known}")


def reference_center(reference: dict, field: int) -> tuple[float, float]:
    """The reference's centre: ``[reference.mosaic]`` ``ra_center``/``dec_center`` when set, else the field's.

    Parameters
    ----------
    reference : dict
        The run's ``[reference]`` table.
    field : int
        The reference's field (Roman tile).

    Returns
    -------
    tuple of float
        ``(ra, dec)`` [deg], as the reference stage centres its mosaic.
    """
    mosaic = reference["mosaic"]
    if mosaic.get("ra_center", "") == "":
        return coverage.tile_center(field)
    return float(mosaic["ra_center"]), float(mosaic["dec_center"])


#: A reference's mosaic: its centre ``(ra, dec)`` [deg], its WCS and the tiles under its footprint.
Mosaic = tuple[tuple[float, float], Any, frozenset[int]]


def reference_mosaic(reference: dict, field: int) -> Mosaic:
    """The mosaic of the run's ``[reference]`` table for ``field``."""
    mosaic = reference["mosaic"]
    return _mosaic(reference_center(reference, field), int(mosaic["naxis1"]), int(mosaic["naxis2"]),
                   float(mosaic["cdelt1"]), float(mosaic["cdelt2"]), float(mosaic["rotation"]))


@functools.lru_cache(maxsize=1 << 15)
def _mosaic(center: tuple[float, float], naxis1: int, naxis2: int, cdelt1: float, cdelt2: float,
            rotation: float) -> Mosaic:
    """:func:`reference_mosaic`'s, kept: about 1 ms each, and the larger part of a plan over many tiles."""
    w = coverage.make_refimage_wcs(*center, naxis1, naxis2, cdelt1, cdelt2, rotation)
    return center, w, frozenset(coverage.reference_tiles(w, naxis1, naxis2))


def rows_by_tile(pool: Iterable[tuple[tuple, dict]]) -> dict[tuple[int, int], dict[tuple, dict]]:
    """The L2 rows of ``pool`` under each ``(field, fid)`` their ``overlapfields`` list, by L2 key."""
    found: dict[tuple[int, int], dict[tuple, dict]] = defaultdict(dict)
    for k, row in pool:
        for tile in row["overlapfields"]:
            found[tile, k[2]][k] = row
    return found


def coverage_candidates(by_tile: Mapping[tuple[int, int], dict[tuple, dict]], mosaic: Mosaic,
                        fid: int) -> dict[tuple, dict]:
    """The rows a reference may take: those of its filter that overlap any tile under its mosaic, by L2 key."""
    found: dict[tuple, dict] = {}
    for tile in mosaic[2]:
        found.update(by_tile.get((tile, fid), {}))
    return found


def choose_by_coverage(reference: dict, mosaic: Mosaic, candidates: Mapping[tuple, dict]) -> generations.Choice:
    """The frames a reference takes of its ``candidates``, and why their estimated coverage is refused.

    Walked in ``mjdobs`` order, then distance from the reference's centre, then L2 key, through
    :func:`rapidpipe.products.coverage.select_refimage_inputs`.

    Parameters
    ----------
    reference : dict
        The run's ``[reference]`` table.
    mosaic : Mosaic
        The reference's (:func:`reference_mosaic`).
    candidates : mapping
        L2 key to row (:func:`coverage_candidates`).

    Returns
    -------
    frames : list of (expid, sca, job)
        The chosen frames, in the order they are walked.
    refusal : str or None
        ``"estimated coverage X < Z ..."`` when they cover too little of it, else ``None``.
    """
    chosen, (center, w, _) = reference["selection"], mosaic
    walked = sorted(candidates.items(), key=lambda kv: coverage.candidate_order(
        kv[1]["mjdobs"], kv[1]["ra0"], kv[1]["dec0"], kv[0], center))
    picked, estimate, _, decision = coverage.select_refimage_inputs(
        w, int(reference["mosaic"]["naxis1"]), int(reference["mosaic"]["naxis2"]),
        [row["corners"] for _, row in walked],
        float(chosen["min_coverage_depth"]), float(chosen["min_coverage_fraction"]),
        float(chosen["max_coverage_depth"]), float(chosen["max_coverage_fraction"]), int(chosen["max_frames"]),
        float(chosen["coverage_estimate_tolerance"]))
    refusal = (f"estimated coverage {estimate:.3f} < {chosen['min_coverage_fraction']}"
               f" (pixels at depth {chosen['min_coverage_depth']} or more, {len(picked)} of"
               f" {len(walked)} candidate frames)") if decision == "reject" else None
    return [(k[0], k[1], row["job"]) for k, row in (walked[i] for i in picked)], refusal


def select_by_coverage(reference: dict, pool: list[tuple[tuple, dict]],
                       needs: dict[tuple[int, int], list]) -> dict[tuple[int, int], str]:
    """Choose each needed reference's frames by coverage (``selection_type = "coverage"``), in place.

    Parameters
    ----------
    reference : dict
        The run's ``[reference]`` table.
    pool : list of (key, row)
        The selected official L2 rows a reference may take (before the bound, when set).
    needs : dict
        ``(field, fid)`` to an empty list, filled with the chosen ``(expid, sca, job)``
        (:func:`choose_by_coverage`) unless they are refused.

    Returns
    -------
    dict
        ``(field, fid)`` to the reason it is held, ``"estimated coverage X < Z ..."``.
    """
    held, by_tile = {}, rows_by_tile(pool)
    mosaics = {field: reference_mosaic(reference, field) for field, _ in needs}
    for field, fid in sorted(needs):
        frames, refusal = choose_by_coverage(reference, mosaics[field],
                                             coverage_candidates(by_tile, mosaics[field], fid))
        if refusal is not None:
            held[field, fid] = refusal
            continue
        needs[field, fid].extend(frames)
    return held


@dataclasses.dataclass(frozen=True)
class Tile:
    """One ``(field, fid)`` under the rule ``doubling``: its ``passes`` in order, its ``generations`` so
    far and ``choose``, the frames the coverage selection takes from its first n passes."""

    passes: list[generations.Pass]
    generations: list[generations.Generation]
    choose: Callable[[int], generations.Choice]


def tiles_in_passes(snap: Snapshot, rows: Mapping[tuple, dict],
                    pass_of: Mapping[tuple, generations.PassId]) -> dict[tuple[int, int], Tile]:
    """Every ``(field, fid)`` one of ``rows`` is centred on, as the rule ``doubling`` sees it, in order.

    Parameters
    ----------
    snap : Snapshot
        The pass's read of the tables.
    rows : mapping
        The selected official L2 rows, by key.
    pass_of : mapping
        Each row's pass (:func:`row_passes`).
    """
    reference, by_tile = snap.settings["reference"], rows_by_tile(rows.items())

    def tile(field: int, fid: int, mosaic: Mosaic) -> Tile:
        candidates = coverage_candidates(by_tile, mosaic, fid)
        passes = generations.passes_on_tile(((k, row["mjdobs"]) for k, row in candidates.items()), pass_of)

        @functools.cache
        def choose(n: int) -> generations.Choice:
            return choose_by_coverage(reference, mosaic, {k: candidates[k] for p in passes[:n] for k in p.keys})
        return Tile(passes, snap.generations.get((field, fid), []), choose)
    mosaics = {field: reference_mosaic(reference, field) for field in {row["field"] for row in rows.values()}}
    return {(field, fid): tile(field, fid, mosaics[field])
            for field, fid in sorted({(row["field"], k[2]) for k, row in rows.items()})}


def sky_areas(reference: dict, rows: Mapping[tuple, dict]) -> dict[int, int]:
    """The sky area of every tile the L2 ``rows`` overlap, named by its lowest tile, all filters together, under the
    run's ``[reference]`` table.

    Two tiles are in one area when a job on one can read what a job on the other made or was given: when an image
    overlaps both; when one lies under the mosaic of the other's reference, which takes any frame that overlaps a
    tile there (:func:`coverage_candidates`); and when they are neighbours, since a source is matched against the
    objects of its own tile and the tiles beside it, of every filter.
    """
    groups = [{row["field"], *row["overlapfields"]} for row in rows.values()]
    tiles = set().union(*groups)
    groups += [{field, *(reference_mosaic(reference, field)[2] & tiles)} for field in {row["field"] for row in rows.values()}]
    groups += [{tile, *tiles.intersection(field_neighbours(tile))} for tile in tiles]
    return generations.connected(groups)


def _holding(job: Mapping[str, Any]) -> bool:
    """Whether a job keeps another of its stage and key from being planned: in work, failed or refused its binding."""
    return job["state"] in ("launched", "running", "failed") or job["state"] == "published" and bool(job.get("refusal"))


def _by_own_passes(snap: Snapshot, pass_of: Mapping[tuple, generations.PassId],
                   tiles: Mapping[tuple[int, int], Tile]) -> Callable[[tuple], generations.Search]:
    """What an image of the snapshot with no search yet is searched against, by :func:`generations.search_of`."""
    def search(k: tuple) -> generations.Search:
        tile = tiles[snap.l2[k]["field"], k[2]]
        return generations.search_of(pass_of[k], tile.passes, tile.generations, tile.choose)
    return search


def _by_twin(snap: Snapshot, handed: generations.Handed) -> Callable[[tuple], generations.Search]:
    """The same on an injected side, by :func:`generations.search_handed`."""
    passed_over = _passed_over(snap, handed)

    def search(k: tuple) -> generations.Search:
        need = snap.l2[k]["field"], k[2]
        return generations.search_handed(handed.searches.get(_named(snap.l2[k].get("stem"), k[2])),
                                         snap.generations.get(need, []), functools.partial(passed_over, need))
    return search


def _named(stem: str | None, fid: int) -> tuple[str, int, int] | None:
    """An image as both sides of a label know it: its exposure's name, its detector and its filter id."""
    ids = stem_ids(stem or "")
    return ids and (ids["name"], ids["sca"], fid)


def _failed_intakes(snap: Snapshot) -> set[tuple[str, int, int]]:
    """The images (:func:`_named`) with no official row whose latest intake failed or was refused its binding."""
    latest = {j["scope"]["file"]: j for j in snap.jobs if j["stage"] == "intake" and not never_submitted(j)}
    taken_in = {row.get("stem") for row in snap.l2.values()}
    return {_named(stem, _fid(stem_ids(stem)["filter"], snap.fids)) for stem, j in latest.items()
            if j["state"] not in PENDING and _holding(j) and stem not in taken_in}


def _passed_over(snap: Snapshot, handed: generations.Handed) -> Callable[[tuple[int, int], int], str | None]:
    """Why an injected side passes over generation n of a tile it was ``handed``, ``None`` when it does not: a frame
    of it will not come, or its own reference job for it was refused for its coverage."""
    lost = _failed_intakes(snap)

    def passed_over(need: tuple[int, int], n: int) -> str | None:
        made = handed.generations.get(need, {}).get(n)
        if made is not None and any((name, sca, need[1]) in lost for name, sca in made.frames):
            return generations.FRAME_LOST
        return (generations.SHORT_OF_COVERAGE if any(g.refused and g.n == n for g in snap.generations.get(need, []))
                else None)
    return passed_over


def _searches(snap: Snapshot, images: Iterable[tuple], held: Collection[tuple],
              search: Callable[[tuple], generations.Search]) -> dict[tuple, generations.Search]:
    """What each of ``images`` is searched against under the rule ``doubling``: by its search's own job once
    it has one, official or among the ``held`` keys, else as ``search`` says; not searched when that job was
    refused for its coverage."""
    refused = _refused_differences(snap)
    made = {diff.key: (generations.Search(generations.NOT_SEARCHED, diff.n, reason=generations.FRAME_NOT_COVERED)
                       if job in refused else generations.Search(generations.SEARCH, diff.n, diff.reference))
            for job, diff in sorted(snap.differences.items())
            if diff.purpose == generations.SEARCH and (job in refused or diff.key in snap.diffs or diff.key in held)}
    remade = {diff.key for diff in snap.differences.values() if diff.purpose == generations.HISTORY}
    found = {}
    for k in images:
        found[k] = made.get(k) or search(k)
        if k in remade and k not in made and found[k].state != generations.NOT_SEARCHED:
            found[k] = generations.Search(generations.NOT_SEARCHED, reason=generations.ALREADY_HISTORY)
    return found


def image_searches(snap: Snapshot, handed: generations.Handed | None = None
                   ) -> dict[tuple[int, int, int], generations.Search]:
    """What every official image of the snapshot's dataset is searched against, as a pass that selects them all
    decides it; empty but under ``[reference.generations] rule = "doubling"``.

    For a reader of a run and not its planner: a row whose stem names no pass, which a pass refuses, is left out.
    ``handed`` is what the pass of a label's injected side is handed (:func:`hand_over`).
    """
    if generations.rule_of(snap.settings) != generations.DOUBLING:
        return {}
    rows = _rows_with_passes(snap)
    if handed is not None:
        return _searches(snap, rows, _held_differences(snap), _by_twin(snap, handed))
    pass_of = row_passes(rows)
    return _searches(snap, rows, _held_differences(snap),
                     _by_own_passes(snap, pass_of, tiles_in_passes(snap, rows, pass_of)))


def _rows_with_passes(snap: Snapshot) -> dict[tuple, dict]:
    """The official L2 rows whose stem names a pass."""
    return {k: row for k, row in snap.l2.items() if (stem_ids(row.get("stem") or "") or {}).get("pass") is not None}


def _refused_differences(snap: Snapshot) -> set[int]:
    """The run's difference jobs refused for their coverage."""
    return {j["id"] for j in snap.jobs if coverage_refused(j, "difference")}


def _held_differences(snap: Snapshot) -> set[tuple[int, int, int]]:
    return {_l2key(j["scope"]) for j in snap.jobs if j["stage"] == "difference" and not never_submitted(j)
            and _holding(j) and not coverage_refused(j, "difference")}


def _seen_again(rows: Mapping[tuple, dict], pass_of: Mapping[tuple, generations.PassId],
                tiles: Mapping[tuple[int, int], Tile]) -> set[tuple[int, int]]:
    """The ``tiles`` that have had their second pass (:func:`generations.seen_again`) by ``rows`` and no others."""
    own: dict[tuple[int, int], set[generations.PassId]] = defaultdict(set)
    for k, row in rows.items():
        own[row["field"], k[2]].add(pass_of[k])
    return {need for need, ids in own.items() if generations.seen_again(ids, generations.passes_on_tile(
        ((k, rows[k]["mjdobs"]) for p in tiles[need].passes for k in p.keys if k in rows), pass_of))}


def _with_injected_side(snap: Snapshot, rows: Mapping[tuple, dict], pass_of: Mapping[tuple, generations.PassId],
                        tiles: Mapping[tuple[int, int], Tile]) -> list[str]:
    """The stems that have an injected side under ``[reference.generations] injected_at_second_pass``, of the delivered
    run's ``rows`` before its clock: every image on a tile seen again by then, and every frame of a generation such a
    tile hands over (:func:`hand_over`), a neighbouring tile's among them."""
    again = _seen_again(rows, pass_of, tiles)
    images = {k for k, row in rows.items() if (row["field"], k[2]) in again}
    frames = {(expid, sca, need[1]) for need in again for g in snap.generations.get(need, []) if not g.refused
              for expid, sca in g.frames}
    return sorted(rows[k]["stem"] for k in images | frames if k in rows)


def hand_over(snap: Snapshot) -> generations.Handed:
    """What the delivered side of a label under ``[reference.generations] rule = "doubling"`` hands its injected
    side, from the delivered run's snapshot: see :class:`rapidpipe.foundation.generations.Handed`. With
    ``injected_at_second_pass`` a tile is seen again by the rows before the replay clock the run's jobs carry, its own
    sky area's where the run keeps several. Of a run that replays its data, whether a tile may still build a
    generation is judged at that clock too, and each generation says the clock it was built at."""
    rows = _rows_with_passes(snap)
    pass_of = row_passes(rows)
    tiles = tiles_in_passes(snap, rows, pass_of)
    jobs = [j for j in snap.jobs if not never_submitted(j)]
    references = [((int(j["scope"]["field"]), int(j["scope"]["fid"])), j) for j in jobs
                  if j["stage"] == "reference" and _holding(j) and not coverage_refused(j)]
    failed = {need for need, j in references if j["state"] not in PENDING}
    taking_in = any(j["stage"] in ("psf", "intake") and j["state"] in PENDING for j in jobs)
    replays = generations.replay_step(snap.settings) > 0
    clocks = tile_clocks(rows, *replay_clocks(snap, rows), snap.at) if replays else {}

    def stands(tile: int) -> float:
        return snap.at if (clock := clocks.get(tile)) is None or clock == generations.PRESENT else clock
    building = {need for need, tile in tiles.items() if taking_in or generations.due_generation(
        tile.passes, tile.generations, stands(need[0]), tile.choose) is not None}
    built_at = {j["id"]: j["scope"].get("clock") for j in jobs if j["stage"] == "reference"}

    handed = snap.generations
    if generations.injected_at_second_pass(snap.settings):
        again = _seen_again({k: row for k, row in rows.items() if (clock := clocks.get(row["field"])) is None
                             or row["mjdobs"] < clock}, pass_of, tiles)
        handed = {need: made for need, made in handed.items() if need in again}

    def frames(of: generations.Generation, fid: int) -> frozenset[tuple[str, int]]:
        named = ((_named((snap.l2.get((expid, sca, fid)) or {}).get("stem"), fid), sca) for expid, sca in of.frames)
        return frozenset(name[:2] if name else ("an exposure with no name", sca) for name, sca in named)
    searches = dict.fromkeys(_failed_intakes(snap), generations.Search(
        generations.NOT_SEARCHED, reason=generations.TWIN_NOT_TAKEN_IN))
    for k, search in _searches(snap, rows, _held_differences(snap), _by_own_passes(snap, pass_of, tiles)).items():
        if search.state == generations.WAITS and (rows[k]["field"], k[2]) in failed:
            search = generations.Search(generations.NOT_SEARCHED, search.n, reason=generations.TWINS_REFERENCE_FAILED)
        searches[_named(rows[k]["stem"], k[2])] = search
    return generations.Handed(
        {need: {g.n: generations.HandedGeneration(g.passes, frames(g, need[1]), built_at.get(g.job))
                for g in made if not g.refused} for need, made in handed.items()},
        searches, frozenset(building | {need for need, _ in references}),
        clocks if replays else None, min((row["mjdobs"] for row in rows.values()), default=0.0))


def psf_input(snap: Snapshot, fid: int, sca: int, kind: str = "science",
              psf_set: str | None = None) -> dict:
    """The official PSF of a filter and SCA as a job's input row, with the binding it was read through.

    Parameters
    ----------
    snap : Snapshot
        The pass's read of the tables.
    fid, sca : int
        The filter and SCA.
    kind : str
        The ``psfs`` key's kind, ``science`` by default.
    psf_set : str or None
        The reference PSF set the row belongs to; ``None`` for a science PSF.

    Returns
    -------
    dict
        ``{"product", "key", "source_job", "binding"}``; ``NotFound`` when the dataset has no
        official row of that key.
    """
    if (fid, sca, kind, psf_set) not in snap.psfs:
        named = f" of set {psf_set!r}" if psf_set else ""
        raise NotFound(f"no official {kind} psfs row{named} for fid {fid} sca {sca} in {snap.dataset}")
    job, binding = snap.psfs[fid, sca, kind, psf_set]
    key = {"dataset": snap.dataset, "fid": fid, "sca": sca, "kind": kind}
    if psf_set:
        key["psf_set"] = psf_set
    return {"product": "psfs", "key": key, "source_job": job, "binding": binding}


def reference_psf_mode(snap: Snapshot) -> tuple[str, str, bool]:
    """The run's ``[difference] reference_psf`` mode, its ``reference_psf_set``, and whether a job
    that may read the set names its row.

    Parameters
    ----------
    snap : Snapshot
        The pass's read of the tables.

    Returns
    -------
    tuple of (str, str, bool)
        The mode (``measured`` when the body has none), the set's name (empty when none), and
        True under ``"precomputed"``, and under ``"measured"`` with a set named (its fallback).
    """
    settings = snap.settings.get("difference", {})
    reference_set = settings.get("reference_psf_set", "")
    mode = settings.get("reference_psf", "measured")
    return mode, reference_set, mode == "precomputed" or (mode == "measured" and bool(reference_set))


def reference_psf_inputs(snap: Snapshot, fid: int, sca: int) -> list[dict]:
    """The reference PSF set's row a difference job names, when the run's settings bind one.

    Parameters
    ----------
    snap : Snapshot
        The pass's read of the tables.
    fid, sca : int
        The filter and SCA.

    Returns
    -------
    list of dict
        One :func:`psf_input` row of ``[difference] reference_psf_set`` under ``reference_psf =
        "precomputed"``, and under ``"measured"`` with a set named (its fallback); else empty.
        ``NotFound`` when the set has no official row of the filter and SCA.
    """
    _, reference_set, bind_reference = reference_psf_mode(snap)
    return [psf_input(snap, fid, sca, "reference", reference_set)] if bind_reference else []


def packet_catalogs(snap: Snapshot) -> list[str]:
    """The catalogs a packet job names: each of ``gaia``, ``ned``, ``lvs`` and ``ss`` whose
    ``[packet] <name>_match`` is on.

    Parameters
    ----------
    snap : Snapshot
        The pass's read of the tables.

    Returns
    -------
    list of str
        The names, in that order; ``NotFound`` names any the dataset has no official
        ``catalogs`` binding for.
    """
    # A switch the run's body lacks is off: a body stored without that catalog's switch
    # is of a run that never named the catalog.
    wanted = [n for n in ("gaia", "ned", "lvs", "ss") if snap.settings["packet"].get(f"{n}_match", False)]
    missing = [n for n in wanted if n not in snap.catalogs]
    if missing:
        raise NotFound(f"the run has no official catalogs binding named {', '.join(missing)} for the"
                       f" packet stage, and [packet] {', '.join(f'{n}_match' for n in missing)} is on")
    return wanted


#: The frames handed for each reference of a run: ``(field, fid)`` to its frames, each the exposure's
#: name (:func:`stem_ids`) and the detector.
Given = Mapping[tuple[int, int], Iterable[tuple[str, int]]]


def handed_frames(snap: Snapshot, given: Given) -> tuple[dict[tuple[int, int], list], dict[tuple[int, int], str]]:
    """The official L2 rows of each reference's handed frames, and what a reference short of any waits for.

    A frame is found among every official L2 row of the dataset, whatever the pass's selection, by
    the stem its intake read; a row with no stem (an import's) answers to no name.

    Parameters
    ----------
    snap : Snapshot
        The pass's snapshot.
    given : mapping
        The frames handed for each reference (:data:`Given`).

    Returns
    -------
    frames : dict
        ``(field, fid)`` to its ``(expid, sca, job)`` rows in ``mjdobs`` order, empty while any is missing.
    waits : dict
        ``(field, fid)`` to the reason it is held, for each with a frame missing.

    Raises
    ------
    ValueError
        A reference is handed no frame.
    """
    rows = {(ids["name"], sca, fid): (row["mjdobs"], expid, sca, row["job"])
            for (expid, sca, fid), row in snap.l2.items() if (ids := stem_ids(row.get("stem") or ""))}
    frames, waits = {}, {}
    for (field, fid), handed in given.items():
        wanted = sorted(set(handed))
        if not wanted:
            raise ValueError(f"the reference of field {field} fid {fid} is handed no frame")
        missing = [(name, sca) for name, sca in wanted if (name, sca, fid) not in rows]
        frames[field, fid] = [] if missing else [r[1:] for r in sorted(rows[n, s, fid] for n, s in wanted)]
        if missing:
            more = f" and {len(missing) - 3} more" if len(missing) > 3 else ""
            waits[field, fid] = (f"waits for the official L2 rows of {len(missing)} of its {len(wanted)} handed"
                                 f" frames: {', '.join(f'{n} sca {s}' for n, s in missing[:3])}{more}")
    return frames, waits


def _selected(snap: Snapshot, selection: Selection) -> dict[tuple[int, int, int], dict]:
    """The official L2 rows the selection admits, by key."""
    names = selection.filters if selection.filters is not None else {"F" + n[1:] for n in snap.fids}
    fids = {_fid(name, snap.fids) for name in names}
    return {k: row for k, row in snap.l2.items()
            if selection.admits_row(row.get("stem"), k[1], k[2], fids, row["program"], row["mjdobs"])}


def plan(snap: Snapshot, stems: Iterable[str], selection: Selection,
         max_intake: int = 100, max_submissions: int | None = None,
         ids: Mapping[str, int | None] | None = None,
         given: Given | generations.Handed | None = None) -> tuple[list[dict], dict]:
    """Every submission one pass makes, and the pass's counts: :func:`_plan_at` the time the snapshot was
    read, or for a run that replays its data at the replay's clock (the module's text, "The replay").

    A replaying pass's counts have ``replay``: its ``clock`` [MJD], the earliest still behind the time now of a run
    that keeps several, the snapshot's own time once every one has reached it and ``None`` while none has its first
    step; ``present``, whether every clock has reached the time now; and ``rows_after``, how many selected official
    L2 rows lie at or after the clock of their own area. Each reference, difference and packet it plans behind the
    present carries its area's ``clock`` in its scope.

    With ``replay_areas`` a pass that has no file still to take in also says ``clocks``, :func:`tile_clocks` of its
    rows, for the products duty of a label. The clocks of any other pass are those the run's jobs carry.

    A pass handed a delivered side that replays (``given``, :func:`hand_over`) keeps its own clocks the same way,
    on that side's steps, and moves none past where that side's stands on the area's tiles.
    """
    how = max_intake, max_submissions, ids, given
    step = generations.replay_step(snap.settings)
    twin = given if isinstance(given, generations.Handed) else None
    if not step or twin is not None and twin.clocks is None:
        return _plan_at(snap, stems, selection, *how)[:2]
    stems, rows = list(stems), _selected(snap, selection)
    area_of, clocks = replay_clocks(snap, rows)
    times: dict[Any, list[float]] = defaultdict(list)
    reached: dict[Any, float] = {}                # on an injected side, where the delivered side's clock stands on each area
    for row in rows.values():
        area = area_of(row["field"])
        times[area].append(row["mjdobs"])
        if twin is not None:
            there = twin.clocks.get(row["field"], generations.PRESENT)
            reached[area] = min(reached.get(area, generations.PRESENT), -generations.PRESENT if there is None else there)
    first = twin.first if twin is not None else min((min(t) for t in times.values()), default=0.0)
    while True:
        behind = {area: clock for area, clock in clocks.items() if clock is None or clock < snap.at}
        seen = {k: row for k, row in rows.items() if (area := area_of(row["field"])) not in behind
                or behind[area] is not None and row["mjdobs"] < behind[area]}
        out, counts, taking_in, at_work = _plan_at(dataclasses.replace(snap, l2=seen), stems, selection, *how,
                                                   replay=Replay(area_of, behind, snap.l2))
        idle = [area for area in behind if area not in at_work]
        if taking_in or None in at_work:
            break
        moved = False
        for area in idle:
            later = min((t for t in times[area] if clocks[area] is None or t >= clocks[area]), default=None)
            to = generations.PRESENT if later is None else generations.step_end(first, step, later)
            if twin is None or to <= reached.get(area, -generations.PRESENT):     # never past the delivered side's clock
                clocks[area], moved = to, True
        if not moved:
            break
    for item in out:
        if item["stage"] in ("reference", "difference", "packet"):
            clock = behind.get(area_of(_tile_of(item, snap.l2)))
            if clock is not None:
                item["scope"]["clock"] = clock
    counts["replay"] = {**replay_stands(clocks, snap.at), "rows_after": len(rows) - len(seen)}
    if generations.replay_areas(snap.settings) and not taking_in:
        counts["clocks"] = tile_clocks(rows, area_of, clocks, snap.at)
    return out, counts


def replay_stands(clocks: Mapping[int, float | None], at: float) -> dict:
    """``clock`` and ``present`` of a pass's ``replay`` (:func:`plan`), from each area's clock and the time now ``at``."""
    behind = [clock for clock in clocks.values() if clock is None or clock < at]
    return {"clock": min((c for c in behind if c is not None), default=None) if behind else at, "present": not behind}


def tile_clocks(rows: Mapping[tuple, dict], area_of: Callable[[int | None], int | None],
                clocks: Mapping[int, float | None], at: float) -> dict[int, float | None]:
    """Where the clock of each tile one of ``rows`` is centred on stands, its area's (:func:`replay_clocks`): an MJD,
    :data:`generations.PRESENT` once it has reached the time now ``at``, ``None`` before its first step."""
    stands = {area: clock if clock is None or clock < at else generations.PRESENT for area, clock in clocks.items()}
    return {tile: stands[area_of(tile)] for tile in {row["field"] for row in rows.values()}}


#: The one area of a run that keeps one clock.
WHOLE = -1


@dataclasses.dataclass(frozen=True)
class Replay:
    """Where a replaying pass stands: the area of a tile (``None`` for a tile of none), the clock [MJD] of each area
    ``behind`` the time now (``None`` before its first step), and every ``l2`` row of the dataset, before the clock
    and after."""

    area_of: Callable[[int | None], int | None]
    behind: Mapping[int, float | None]
    l2: Mapping[tuple, dict]

    def area(self, item: Mapping[str, Any]) -> int | None:
        """The area a job or a submission is on, ``None`` for one on no area's tile."""
        return self.area_of(_tile_of(item, self.l2))


def _tile_of(item: Mapping[str, Any], l2: Mapping[tuple, dict]) -> int | None:
    """The tile a job or a submission is on: a reference's own, the one the image of a difference or a packet is
    centred on, and ``None`` for any other."""
    if item["stage"] == "reference":
        return int(item["scope"]["field"])
    if item["stage"] in ("difference", "packet"):
        return (l2.get(_l2key(item["scope"])) or {}).get("field")
    return None


def replay_clocks(snap: Snapshot, rows: Mapping[tuple, dict]
                  ) -> tuple[Callable[[int | None], int | None], dict[int, float | None]]:
    """The area of a tile, and where each area's replay clock stood when the run last made a job on it
    (:func:`generations.recorded_clock`).

    Without ``[reference.generations] replay_areas`` everything is in one area, :data:`WHOLE`, whose clock is the
    run's. ``rows`` are the L2 rows the run works.
    """
    if not generations.replay_areas(snap.settings):
        return lambda tile: WHOLE, {WHOLE: generations.recorded_clock(j["scope"] for j in snap.jobs)}
    areas = sky_areas(snap.settings["reference"], rows)
    scopes = defaultdict(list)
    for job in snap.jobs:
        scopes[areas.get(_tile_of(job, snap.l2))].append(job["scope"])
    return areas.get, {area: generations.recorded_clock(scopes[area]) for area in set(areas.values()) or {WHOLE}}


def _plan_at(snap: Snapshot, stems: Iterable[str], selection: Selection,
             max_intake: int = 100, max_submissions: int | None = None,
             ids: Mapping[str, int | None] | None = None,
             given: Given | generations.Handed | None = None,
             replay: Replay | None = None) -> tuple[list[dict], dict, bool, set[int | None]]:
    """Every submission one pass makes at the snapshot's clock, the pass's counts, whether a file of the
    selection is in its intake or still to be taken in, and the areas of a ``replay`` with something planned, put
    off or in work (``None`` among them for a job on no area's tile); reads nothing but its arguments.

    A submission is ``{"stage", "scope", "inputs", "expects"}``, ``job submit``'s arguments.
    ``ids`` is the ``expid`` of every new admitted stem's exposure name (:func:`exposure_ids`,
    resolved by the pass before it plans): each intake's scope carries its stem's, the 18 SCAs
    of an exposure the same one, and the ``exposures`` expectation rides on the first intake
    of an id that nothing holds (``snap.exposures``) or claims (a pending intake's scope).
    A name absent from ``ids`` is a ``KeyError``; a name whose id is ``None`` (a dry run's, for
    an exposure ``exposure_ids`` does not hold yet, :func:`known_exposure_ids`) plans with
    ``expid`` null, its ``exposures`` expectation on its first intake, and is listed under the
    counts' ``unassigned``.
    With ``max_submissions``, only the first that many are made, in stage order, and
    ``deferred`` counts the rest; the next pass plans them again. (An exposure's
    ``exposures`` expectation rides on its first SCA's intake, earlier in the order than
    its other SCAs', so a cut never strands it.) A difference is planned only while the
    run's pending differences and the pass's own number fewer than the run's ``[batch]
    max_differences_in_flight`` (:data:`DIFFERENCES_IN_FLIGHT` without the key), and
    ``deferred_differences`` counts the rest; no other stage is held by it, and a value under
    1, which would defer every difference for ever, is a ``ValueError``. A job published but refused its binding
    (``refusal`` set) is reported under ``failed`` with a failed one, each with its
    ``refusal``, and like a failed one holds its key: neither is submitted again, but for two.
    A job :func:`never_submitted` is planned as if its row were not there, except that while an
    intake it was for is still to be made again, no reference is planned, as while one is pending.
    A reference refused for its coverage (:func:`coverage_refused`), when it is its field and
    filter's latest, is planned again once the coverage selection gives it a frame the refused
    job did not have.
    With ``given`` (:data:`Given`, an empty one included) the pass plans the references it is
    handed and no other, each from exactly its handed frames once all are official
    (:func:`handed_frames`), whatever intake is pending; a refused one again only when its handed
    frames are not the refused job's. ``None`` is a pass handed nothing, which chooses.
    Under ``[reference.generations] rule = "doubling"`` the references, differences and packets are
    planned by that rule (the module's text), at the snapshot's clock ``snap.at``; the cut keeps
    :data:`DOUBLING_ORDER`; the counts' ``images`` is :func:`generations.tally` of the selected
    images and ``history_owed`` how many are still to have a history difference, those in work or
    failed included and those refused for their coverage not, on the tiles that have caught up. With
    ``injected_at_second_pass`` the counts' ``injected_side`` is the selected images that have an injected side by
    then, by stem (:func:`_with_injected_side`), for the products duty of a label. What such a
    pass is ``given``, a label's injected
    side's, is its delivered side (:func:`hand_over`), which it then follows; frames alone are a
    ``ValueError`` there, and a delivered side under any other rule. In a ``replay``'s pass each area behind the
    time now is planned at its own clock, and no reference of it while a search or a packet of it is planned, put
    off or in work; the snapshot's ``l2`` is then the rows before their area's clock.
    """
    ids = ids or {}
    doubling = generations.rule_of(snap.settings) == generations.DOUBLING
    following = given if isinstance(given, generations.Handed) else None
    if given is not None and doubling != (following is not None):
        raise ValueError(f"a pass is handed a delivered side's generations under [reference.generations] rule"
                         f" {generations.DOUBLING!r}, and its references' frames under any other")
    d = snap.dataset
    # The selected filters' fids by pipeline name; every filter of the table when none is selected.
    names = selection.filters if selection.filters is not None else {"F" + n[1:] for n in snap.fids}
    fids = {name: _fid(name, snap.fids) for name in names}
    jobs = [j for j in snap.jobs if not never_submitted(j)]
    run_jobs = defaultdict(list)
    for job in jobs:
        run_jobs[job["stage"]].append(job)
    pending = {s: [j for j in run_jobs[s] if j["state"] in PENDING] for s in STAGES}
    failed = [j for j in jobs if (j["state"] == "failed" and not coverage_refused(j, "difference"))
              or (j["state"] == "published" and j.get("refusal"))]
    taken = {s: [j for j in run_jobs[s] if _holding(j)] for s in STAGES}

    def key(expid, sca, fid):
        return {"dataset": d, "expid": expid, "sca": sca, "fid": fid}

    def scope_l2(job):
        return int(job["scope"]["expid"]), int(job["scope"]["sca"]), int(job["scope"]["fid"])

    def psf(fid, sca, kind, psf_set=None):
        return psf_input(snap, fid, sca, kind, psf_set)

    psf_mode, reference_set, bind_reference = reference_psf_mode(snap)

    out: list[dict] = []
    stems = list(stems)
    admitted = {s: a for s in stems if (a := selection.admits_stem(s)) is not None}
    known = snap.published_stems | {j["scope"]["file"] for j in run_jobs["intake"]}
    new = sorted(s for s in admitted if s not in known)
    claimed: set = set(snap.exposures) | {int(j["scope"]["expid"]) for j in pending["intake"]
                                             if j.get("claims", True)}

    # PSF: per (filter, SCA) of the new stems without an official science row, one job; its stems wait.
    served = set()
    for job in run_jobs["psf"]:
        of = stem_ids(job["scope"]["file"])
        served.add((_fid(of["filter"], snap.fids), of["sca"]))
    unready = {}
    for stem in new:
        a = admitted[stem]
        pair = (fids[a["filter"]], a["sca"])
        if (*pair, "science", None) not in snap.psfs:
            unready.setdefault(pair, stem)
    def psf_job(fid, sca, stem):
        served.add((fid, sca))
        out.append({"stage": "psf", "scope": {"dataset": d, "file": stem}, "inputs": [],
                    "expects": [{"product": "psfs", "key": {"dataset": d, "fid": fid, "sca": sca,
                                                            "kind": "science"}, "binding": None}]})

    for (fid, sca), stem in sorted(unready.items()):
        if (fid, sca) in served:
            continue
        psf_job(fid, sca, stem)
    ready_stems = [s for s in new if (fids[admitted[s]["filter"]], admitted[s]["sca"]) not in unready]
    for stem in ready_stems[:max_intake]:
        a = admitted[stem]
        fid, expid = fids[a["filter"]], ids[a["name"]]
        claim = expid if expid is not None else a["name"]      # an unassigned exposure is claimed by its name
        expects = [{"product": "l2files", "key": key(expid, a["sca"], fid), "binding": None}]
        if claim not in claimed:
            expects.insert(0, {"product": "exposures", "key": {"dataset": d, "expid": expid},
                               "binding": None})
            claimed.add(claim)
        inputs = [psf(fid, a["sca"], "science")]
        if "gaia" in snap.catalogs:            # the intake measures the WCS against it
            inputs.append({"product": "catalogs", "key": snap.catalogs["gaia"]["key"],
                           "source_job": snap.catalogs["gaia"]["job"]})
        out.append({"stage": "intake", "scope": {"dataset": d, "file": stem, "expid": expid},
                    "inputs": inputs, "expects": expects})

    selected = _selected(snap, selection)
    owed = {j["scope"]["file"] for j in snap.jobs if j["stage"] == "intake" and never_submitted(j)}.intersection(new)
    intake_pending = bool(pending["intake"] or owed)
    taking_in = intake_pending or bool(new)
    bound = snap.settings["reference"]["selection"].get("before_mjd")
    after = {k: v for k, v in selected.items() if bound is None or v["mjdobs"] >= float(bound)}

    def reference_psf_wait(fid, sca, rows):
        """Plan the science PSF a reference needs from one of its stems, once, and say why it waits."""
        if (fid, sca) in served:
            return f"waits for the official science psfs row of fid {fid} sca {sca}"
        stems = [snap.l2[e, s, fid].get("stem") for e, s, _ in rows if s == sca]
        stems += [row.get("stem") for (_, s, f), row in sorted(selected.items()) if (s, f) == (sca, fid)]
        stem = next((x for x in stems if x), None)
        if stem is None:
            return f"no official science psfs row of fid {fid} sca {sca}, and no stem to plan its psf job from"
        psf_job(fid, sca, stem)
        return f"waits for the official science psfs row of fid {fid} sca {sca}, its psf job planned"

    # Reference: per (field, filter) a row to be differenced has as its own field, from the rows
    # (before the bound, when set) whose overlapfields list it ("nframes") or any tile under the
    # reference ("coverage"), of any SCA, once no intake is pending; with the bound, once the
    # selection's intake has drained. Handed its references' frames, a pass applies none of this.
    chosen = snap.settings["reference"]["selection"]
    mode = chosen.get("selection_type", "nframes")
    if mode not in coverage.SELECTION_TYPES:
        raise ValueError(f"[reference.selection] selection_type {mode!r} is not one of {coverage.SELECTION_TYPES}")
    min_frames = int(chosen["min_frames"])
    latest = {(int(j["scope"]["field"]), int(j["scope"]["fid"])): j
              for j in sorted(taken["reference"], key=lambda j: j["id"])}
    # (field, fid) -> the frames its latest reference job, refused for its coverage, was given.
    refused = {need: j["frames"] for need, j in latest.items()
               if mode == "coverage" and coverage_refused(j) and "frames" in j}
    held_refs = set(latest) - set(refused)
    if doubling:        # one refused for its coverage is passed over by the rule itself and holds nothing
        refused, held_refs = {}, {(int(j["scope"]["field"]), int(j["scope"]["fid"])) for j in taken["reference"]
                                  if not coverage_refused(j)}
    scope_sca = {}                              # (field, fid) -> the first SCA of the rows it serves
    for (_, sca, fid), row in after.items():
        scope_sca[row["field"], fid] = min(sca, scope_sca.get((row["field"], fid), sca))
    pool = sorted(((k, row) for k, row in selected.items() if bound is None or k not in after),
                  key=lambda kv: (kv[1]["mjdobs"], kv[0]))
    frames: dict[tuple[int, int], list] = {need: [] for need in scope_sca}
    held_why: dict[tuple[int, int], str] = {}
    ready = not intake_pending and (bound is None or all(s in snap.published_stems for s in admitted))
    # (field, fid) -> what a generation's job adds to its scope.
    built_as: dict[tuple[int, int], dict] = {}
    searched_by: Callable[[tuple], generations.Search] | None = None
    with_side: list[str] | None = None
    def stands(tile: int) -> float:
        """Where the pass's clock stands on a tile: the time now, but in an area of a ``replay`` behind it."""
        if replay is None or (area := replay.area_of(tile)) not in replay.behind:
            return generations.PRESENT
        return -generations.PRESENT if (clock := replay.behind[area]) is None else clock

    if following is not None:
        searched_by, passed_over, due = _by_twin(snap, following), _passed_over(snap, following), {}
        for need, made in following.generations.items():
            # A replaying side builds a generation at the clock its delivered side built it at, and not before.
            made = {n: of for n, of in made.items()
                    if (generations.PRESENT if of.clock is None else of.clock) <= stands(need[0])}
            n = generations.due_handed(made, snap.generations.get(need, []), functools.partial(passed_over, need))
            if n is not None:
                due[need], built_as[need] = made[n].frames, generations.generation_scope(n, made[n].passes)
        frames, held_why = handed_frames(snap, due)
        ready = True
    elif given is not None:
        frames, held_why = handed_frames(snap, given)
        ready = True
    elif doubling:
        pass_of = row_passes(selected)
        tiles = tiles_in_passes(snap, selected, pass_of)
        searched_by = _by_own_passes(snap, pass_of, tiles)
        if generations.injected_at_second_pass(snap.settings):
            with_side = _with_injected_side(snap, selected, pass_of, tiles)
        no_psf = {(_fid(of["filter"], snap.fids), of["sca"]) for j in run_jobs["psf"] if j["state"] == "failed"
                  if (of := stem_ids(j["scope"]["file"]))}
        # A frame still to be taken in may be of a tile's first passes; one whose PSF failed never will be.
        coming = set(new) - {s for s in new if (pair := (fids[admitted[s]["filter"]], admitted[s]["sca"])) in unready
                             and pair in no_psf}
        taking_in = intake_pending or bool(coming)
        ready = not taking_in
        frames = {}
        for need, tile in tiles.items() if ready else ():
            if need in held_refs:
                continue
            clock = replay and replay.behind.get(replay.area_of(need[0]))
            n = generations.due_generation(tile.passes, tile.generations, snap.at if clock is None else clock, tile.choose)
            if n is not None:
                frames[need] = list(tile.choose(n)[0])
                built_as[need] = generations.generation_scope(n, (p.id for p in tile.passes[:n]))
    elif mode == "nframes":
        for (expid, sca, fid), row in pool:
            for field in row["overlapfields"]:
                if (field, fid) in frames:
                    frames[field, fid].append((expid, sca, row["job"]))
        held_why = {need: f"{len(rows)} official L2 rows before before_mjd {bound}, fewer than min_frames {min_frames}"
                    for need, rows in frames.items() if bound is not None and len(rows) < min_frames}
    elif ready:
        skip = set(snap.refs) | held_refs
        held_why = select_by_coverage(snap.settings["reference"], pool,
                                      {need: rows for need, rows in frames.items() if need not in skip})
    # With [reference.psfcat] on, the reference's PSF follows [difference] reference_psf.
    psfcat_on = bool(snap.settings["reference"].get("psfcat", {}).get("enabled", False))
    filter_names = {fid: name for name, fid in snap.fids.items()}
    held = []
    if ready:
        for (field, fid), rows in sorted(frames.items()):
            if (field, fid) in held_refs or (field, fid) in snap.refs and not doubling:
                continue
            had, now = refused.get((field, fid)), {(e, s) for e, s, _ in rows}
            if had is not None and (now <= had if given is None else now == had):
                continue                        # it would be refused again; none chosen (short again) is no new frame
            if (field, fid) in held_why:
                held.append({"field": field, "fid": fid, "reason": held_why[field, fid]})
                continue
            if given is None and mode == "nframes" and len(rows) < min_frames:
                continue
            # A handed reference may come before any row of its own field: then its frames' first SCA.
            sca = scope_sca[field, fid] if (field, fid) in scope_sca else min(s for _, s, _ in rows)
            psf_inputs, psf_expects = [], []
            if psfcat_on and psf_mode in ("measured", "science"):
                if (fid, sca, "science", None) not in snap.psfs:
                    held.append({"field": field, "fid": fid, "reason": reference_psf_wait(fid, sca, rows)})
                    continue
                psf_inputs.append(psf(fid, sca, "science"))
            if psfcat_on and bind_reference:
                psf_inputs.insert(0, psf(fid, sca, "reference", reference_set))
            if psfcat_on and psf_mode == "measured":
                stored = refimage_psf_set(field, filter_names[fid])
                psf_expects = [{"product": "psfs",
                                "key": {"dataset": d, "fid": fid, "sca": s, "kind": "reference", "psf_set": stored},
                                "binding": snap.psfs.get((fid, s, "reference", stored), (None, None))[1]}
                               for s in range(1, 19)]
            held_refs.add((field, fid))
            out.append({"stage": "reference",
                        "scope": {"field": field, "fid": fid, "sca": sca, **built_as.get((field, fid), {})},
                        "inputs": [*[{"product": "l2files", "key": key(e, s, fid), "source_job": j}
                                     for e, s, j in rows], *psf_inputs],
                        "expects": [{"product": "refimages",
                                     "key": {"dataset": d, "field": field, "fid": fid},
                                     "binding": snap.ref_bindings.get((field, fid))},
                                    *psf_expects]})

    # Difference: per official L2 row with an official reference, after the bound when one is set,
    # while the run has room under its cap on differences in Batch.
    in_flight_cap = snap.settings.get("batch", {}).get("max_differences_in_flight", DIFFERENCES_IN_FLIGHT)
    if in_flight_cap < 1:
        raise ValueError(f"[batch] max_differences_in_flight {in_flight_cap!r} is under 1: no difference would run")
    room = in_flight_cap - len(pending["difference"])
    deferred_differences = 0
    areas_put_off: set[int | None] = set()
    held_diffs = _held_differences(snap)
    searches = _searches(snap, after, held_diffs, searched_by) if doubling else {}

    def plan_difference(k, ref, purpose, replaces):
        """Plan image ``k``'s difference against reference job ``ref``, if the cap has room, expecting the
        bindings it ``replaces``, by product."""
        nonlocal room, deferred_differences
        (expid, sca, fid), row = k, after[k]
        reference_psf = reference_psf_inputs(snap, fid, sca)
        if room <= 0:
            deferred_differences += 1
            if replay:
                areas_put_off.add(replay.area_of(row["field"]))
            return
        room -= 1
        out.append({"stage": "difference", "scope": {"expid": expid, "sca": sca, "fid": fid, **purpose},
                    "inputs": [{"product": "l2files", "key": key(*k), "source_job": row["job"]},
                               psf(fid, sca, "science"), *reference_psf,
                               {"product": "refimages", "key": {"dataset": d, "field": row["field"],
                                                                "fid": fid}, "source_job": ref}],
                    "expects": [{"product": p, "key": key(*k), "binding": replaces.get(p)}
                                for p in ("diffimages", "sources")]})

    for k, row in sorted(after.items()):
        ref = searches[k].job if doubling else snap.refs.get((row["field"], k[2]))
        if ref is None or k in snap.diffs or k in held_diffs:
            continue
        plan_difference(k, ref, generations.difference_scope(generations.SEARCH, searches[k].n) if doubling else {}, {})

    # History, under doubling: the settled images of each tile that has caught up, in the room searches left.
    owed_history = 0
    in_work = {scope_l2(j) for j in pending["difference"]}
    tried = {(diff.key, diff.reference) for j in taken["difference"]
             if (diff := snap.differences.get(j["id"])) is not None and diff.purpose == generations.HISTORY}
    refused_diffs = _refused_differences(snap)
    too_little = {(diff.key, diff.reference) for job, diff in snap.differences.items() if job in refused_diffs}
    passes = (row_passes(_rows_with_passes(snap)) if doubling and generations.history_needs_another_pass(snap.settings)
              else None)
    on_tile: dict[tuple[int, int], dict] = defaultdict(dict)
    for k, search in searches.items():
        on_tile[after[k]["field"], k[2]][k] = search
    for need, images in sorted(on_tile.items()):
        newest = generations.official_generation(snap.generations.get(need, []))
        building = not ready or need in held_refs or need in frames
        if following is not None and need in following.building:
            # What the delivered side builds at a later clock than this side stands at is no concern of this step's.
            there = (following.clocks or {}).get(need[0])
            building = building or there is None or not stands(need[0]) < there
        frames_of = {(e, s, need[1]) for e, s in newest.frames} if newest and passes else set()
        built_from = {passes[f] for f in frames_of if f in passes}
        for k in generations.history_owed(images, snap.packets, snap.against, newest and newest.job, building,
                                          passes, built_from):
            if (k, newest.job) in too_little:
                continue
            owed_history += 1
            if k not in in_work and (k, newest.job) not in tried:   # one against an earlier reference ends first
                plan_difference(k, newest.job, generations.difference_scope(generations.HISTORY, newest.n),
                                snap.diff_bindings.get(k, {}))

    # Packet: per official source set of a selected key, once; it reads the catalog as it stands. Under
    # doubling, per search's alone, with that search's reference and not the field's of the moment.
    packet_keys = {scope_l2(j) for j in taken["packet"]}
    for k, row in sorted(after.items()):
        if k not in snap.sources or k in snap.packets or k in packet_keys:
            continue
        if doubling:
            of = snap.differences.get(snap.sources[k])
            if of is None or of.purpose != generations.SEARCH:
                continue
            ref = of.reference
        else:
            ref = snap.refs[row["field"], k[2]]
        wanted = packet_catalogs(snap)
        expid, sca, fid = k
        out.append({"stage": "packet", "scope": {"expid": expid, "sca": sca, "fid": fid},
                    "inputs": [{"product": "refimages", "key": {"dataset": d, "field": row["field"],
                                                                "fid": fid},
                                "source_job": ref},
                               *[{"product": "catalogs", "key": snap.catalogs[n]["key"],
                                  "source_job": snap.catalogs[n]["job"]} for n in wanted],
                               psf(fid, sca, "science"),
                               {"product": "sources", "key": key(*k), "source_job": snap.sources[k]}],
                    "expects": [{"product": "packets", "key": key(*k), "binding": None}]})

    at_work: set[int | None] = set()
    if replay:          # an arrival is searched, and its alerts made, before its own pass can close and be built in
        arriving = areas_put_off | {replay.area(s) for s in (*pending["packet"], *pending["difference"], *out)
                                    if s["stage"] == "packet" or s["stage"] == "difference"
                                    and s["scope"].get("purpose") != generations.HISTORY}
        out = [s for s in out if s["stage"] != "reference" or (area := replay.area(s)) not in replay.behind
               or area not in arriving]
        at_work = areas_put_off | {replay.area(s) for s in (*out, *(j for s in STAGES for j in pending[s]))}
    if doubling:
        out.sort(key=lambda item: DOUBLING_ORDER.index(item["scope"].get("purpose", item["stage"])))
    deferred = len(out) - max_submissions if max_submissions is not None and len(out) > max_submissions else 0
    put_off = Counter(s["stage"] for s in out[len(out) - deferred:])
    put_off.update(difference=deferred_differences, intake=max(0, len(ready_stems) - max_intake))
    if deferred:
        out = out[:max_submissions]
    spot = snap.settings.get("batch", {}).get("spot") or {}
    assign_queues(out, spot if spot.get("queue") else None, put_off)
    counts = {"listed": len(stems), "admitted": len(admitted), "new": len(new), "deferred": deferred,
              "deferred_differences": deferred_differences,
              "submitted": {s: sum(1 for o in out if o["stage"] == s) for s in STAGES},
              "pending": {s: len(pending[s]) for s in STAGES},
              "failed": [{"job": j["id"], "stage": j["stage"], "scope": j["scope"],
                          "refusal": j.get("refusal")} for j in failed],
              "held": held}
    if doubling:
        counts.update(images=generations.tally(searches.values()), history_owed=owed_history)
    if with_side is not None:
        counts["injected_side"] = with_side
    unassigned = sorted({admitted[o["scope"]["file"]]["name"] for o in out
                         if o["stage"] == "intake" and o["scope"]["expid"] is None})
    if unassigned:
        counts["unassigned"] = unassigned
    return out, counts, taking_in, at_work


def _in_flight(snap: Snapshot, jobs: Iterable[int]) -> None:
    """Read the snapshot's failed ``jobs`` as running: each is being run again, or is about to be."""
    jobs = set(jobs)
    for job in snap.jobs:
        if job["id"] in jobs and job["state"] == "failed":
            job["state"] = "running"


def yield_claim(cur, job: int) -> bool:
    """Before an intake is submitted again: drop its expectation of its exposure's ``exposures`` row
    where another holds it, the row being official or a pending intake of the same run expecting it;
    whether it was dropped (on the caller's transaction).

    :func:`plan` gives that expectation to one intake of an exposure, and to another once the first
    has failed. A failed intake run again beside such a sister would be the second to bind the key,
    and the publisher refuses a job's whole binding for it, its ``l2files`` row included. Without
    the expectation the intake writes no ``exposures`` row and binds its ``l2files`` row alone, as
    any other detector of the exposure does."""
    cur.execute(
        "DELETE FROM job_inputs i USING jobs j WHERE i.job = %s AND j.id = i.job AND j.stage = 'intake'"
        " AND i.kind = 'expects' AND i.product = 'exposures' AND (EXISTS (SELECT 1 FROM official o"
        " WHERE o.product = 'exposures' AND o.key = i.key AND o.job IS NOT NULL AND o.closed_at IS NULL)"
        " OR EXISTS (SELECT 1 FROM job_inputs s JOIN jobs sj ON sj.id = s.job WHERE s.job <> i.job"
        " AND s.kind = 'expects' AND s.product = 'exposures' AND s.key = i.key AND sj.run = j.run"
        " AND sj.state IN ('launched', 'running')))", (job,))
    return cur.rowcount == 1


def cut_to_stage(submissions: list[dict], counts: dict, stage: str | None) -> list[dict]:
    """The submissions of ``stage`` alone, the other stages' counted as ``cut`` instead of
    ``submitted``; every submission, unchanged, when ``stage`` is ``None``."""
    if stage is None:
        return submissions
    if stage not in STAGES:
        raise ValueError(f"--stage {stage}: not one of {', '.join(STAGES)}")
    kept = [s for s in submissions if s["stage"] == stage]
    counts["cut"] = {s: n for s, n in counts["submitted"].items() if s != stage and n}
    counts["submitted"] = {s: (n if s == stage else 0) for s, n in counts["submitted"].items()}
    return kept


def pass_cap(settings: dict, max_submissions: int | None = None, own_bound: bool = False) -> int | None:
    """A pass's limit on submissions: the run's ``[batch] max_submissions_per_pass``, lowered to
    ``max_submissions`` when that is smaller; with ``own_bound``, ``max_submissions`` in its place
    (a candidate version's work, whose bounds are its own: ``rapidpipe.vpo.products``)."""
    cap = settings.get("batch", {}).get("max_submissions_per_pass")
    if max_submissions is None:
        return cap
    return max_submissions if cap is None or own_bound else min(cap, max_submissions)


def dry_run(conn_factory: Callable[[], Any], run: int, selection: Selection, stems: list[str],
            max_intake: int = 100, stage: str | None = None, max_submissions: int | None = None,
            own_bound: bool = False, owed: Callable[[list[dict]], Iterable[int]] | None = None,
            given: Given | generations.Handed | None = None) -> dict:
    """One pass's plan without the pass: the submissions it would make, as ``job submit``
    takes them, under ``submissions``, with the pass's counts; nothing is recorded or
    submitted and Batch is not asked. ``stage`` keeps one stage's (:func:`cut_to_stage`).

    No exposure id is assigned (:func:`known_exposure_ids`): an intake of an exposure
    ``exposure_ids`` does not hold yet is planned with ``expid`` null in its scope and its
    expected keys, and the exposure's name is listed under ``unassigned``. The pass itself
    assigns each such name its id before it plans, so its submissions differ from these only in
    those ids; ``rapidpipe exposure id --dataset D --name N`` assigns one by hand.
    ``max_submissions``, ``own_bound``, ``owed`` and ``given`` are :func:`run_pass`'s."""
    with conn_factory() as conn:
        snap = snapshot(conn, run)
        ids = known_exposure_ids(conn, snap.dataset, _new_names(snap, stems, selection))
    _in_flight(snap, owed(snap.jobs) if owed else ())
    cap = pass_cap(snap.settings, max_submissions, own_bound)
    submissions, counts = plan(snap, stems, selection, max_intake, cap, ids, given)
    submissions = cut_to_stage(submissions, counts, stage)
    return {"run": run, "selection": selection.summary(), "submissions": submissions, **counts}


def submissions_at_once(settings: dict) -> int:
    """How many of a pass's submissions are made at a time: the run's ``[batch] submissions_at_once``, 1 without the key."""
    given = settings.get("batch", {}).get("submissions_at_once", 1)
    if given < 1:
        raise ValueError(f"[batch] submissions_at_once {given!r} is under 1: nothing would be submitted")
    return int(given)


@contextlib.contextmanager
def own_connections(connect: Callable[[], Any]) -> Iterator[Callable[[], Any]]:
    """For a pass's submissions: ``own()``, a context manager giving the calling thread's connection, which no
    other thread uses. It is opened by ``connect`` at the thread's first call and kept for its next, until a
    call ends in an error (the connection may be lost, or its transaction broken); all are closed at the end.
    Opening one for each submission (its login read from Parameter Store and Secrets Manager) took longer
    than the submission."""
    mine = threading.local()
    with contextlib.ExitStack() as opened:
        @contextlib.contextmanager
        def own() -> Iterator[Any]:
            if getattr(mine, "conn", None) is None:
                mine.conn = opened.enter_context(connect())
            try:
                yield mine.conn
            except BaseException:
                mine.conn = None
                raise
        yield own


def run_pass(conn_factory: Callable[[], Any], run: int, selection: Selection, stems: list[str],
             submit: Callable[[dict], Any],
             max_intake: int = 100, batch: Any = None,
             rerun: Callable[[int, str], Any] | None = None,
             unsent_sets: Callable[[], list[dict]] | None = None, spot: dict | None = None,
             stage: str | None = None, queue: str = "prompt",
             draining: Callable[[], bool] = lambda: False, max_submissions: int | None = None,
             own_bound: bool = False, owed: Callable[[list[dict]], Iterable[int]] | None = None,
             given: Given | generations.Handed | None = None, at_once: int = 1) -> dict:
    """One pass: reconcile with ``batch`` (a Batch client) when given, rerun once through ``rerun``
    (``(job, stage)``, on the prompt queue) each job whose container died for a reason not the
    code's, or whose Spot submission ended unpublished or was hedged (``spot``, the run's
    ``[batch.spot]`` or, for a run without one, its caller's, by which the pass then plans), snapshot, resolve the exposure ids of the admitted stems' names that no
    published intake holds (:func:`exposure_ids`, committed before anything is submitted), plan
    at most ``[batch] max_submissions_per_pass`` submissions, submit each without waiting
    (``submit(item)`` returns the job id); return the summary, with the run's
    ``attempts`` report and, when ``unsent_sets`` is given (the gate's answer, with ``send``, for
    each official set still unstamped and past its send window; the loop's ``--local`` gives
    it), ``held_sets``,
    those the quality gate holds, and ``sets_unsent``, the jobs of the rest: sets a send failed
    to deliver. ``stage`` submits one stage's alone (:func:`cut_to_stage`); such a
    pass never drains. ``queue`` names, under ``queues``, the submissions no Spot queue took
    (``local`` for the loop's ``--local``, whose jobs run here). ``draining`` is asked before each
    rerun and each submission: once it answers true, the pass submits and reruns as the module's
    drain paragraph says, and its summary carries ``draining`` and ``left``, and ``drained`` the
    drain's end; a pass it never answers true for returns what it would without it.
    ``max_submissions`` lowers the run's ``[batch] max_submissions_per_pass`` for this pass, never
    raises it (the products duty's remainder under its ceiling on outstanding jobs, ``rapidpipe.vpo.products``),
    except with ``own_bound``, when it replaces it (:func:`pass_cap`). ``owed`` is given the snapshot's
    jobs, after the reconcile, and answers with the failed ones its caller will itself submit again
    (the products duty's retry): the plan counts each as pending, so an intake among them keeps its
    exposure's claim and holds the references until its frame is in. ``given`` hands the pass the
    frames of each of the run's references, which it then does not choose (:func:`plan`). ``at_once``
    submissions are made at a time, each of several in a thread of its own, so ``submit`` then shares no
    connection between threads (:func:`own_connections`); ``queues`` lists the jobs in the plan's order all
    the same. A submission that raises leaves the others to be made, until ``at_once`` have raised;
    the first error is then raised here."""
    with conn_factory() as conn:
        if batch is not None:
            medians = median_seconds(conn, run) if spot and spot.get("hedge_factor") else None
            checked = reconcile(conn, run, batch, spot, medians)
        else:
            checked = None
        snap = snapshot(conn, run)
        if spot:
            snap = dataclasses.replace(snap, settings={**snap.settings, "batch": {**snap.settings.get("batch", {}), "spot": spot}})
        ids = exposure_ids(conn, snap.dataset, _new_names(snap, stems, selection))
    rerunning = set()
    if checked and rerun is not None:
        for died in checked.get("rerun", []):
            if died["stage"] not in ("difference", "packet") and draining():
                continue                                # stays failed, as a job the code failed
            rerun(died["job"], died["stage"])
            rerunning.add(died["job"])
    # Batch's retry, the rerun in flight or the caller's own retry to come: pending, not failed
    _in_flight(snap, {*(checked["retrying"] if checked else ()), *rerunning, *(owed(snap.jobs) if owed else ())})
    cap = pass_cap(snap.settings, max_submissions, own_bound)
    asked = draining()
    submissions, counts = plan(snap, stems, selection, max_intake, None if asked else cap, ids, given)
    submissions = cut_to_stage(submissions, counts, stage)
    if asked and cap is not None:                       # the cap is the packets' alone
        over = {id(s) for s in [s for s in submissions if s["stage"] == "packet"][cap:]}
        submissions = [s for s in submissions if id(s) not in over]
        counts["deferred"] = len(over)
    queues, made = defaultdict(list), dict.fromkeys(STAGES, 0)
    errors: list[Exception] = []

    def begin(item: dict) -> tuple | None:              # the job's id, or None for one not begun or failed
        if len(errors) >= at_once or (item["stage"] != "packet" and draining()):
            return None
        try:
            return (submit(item),)
        except Exception as exc:  # noqa: BLE001 - raised below, once the others are made
            errors.append(exc)
            return None
    if at_once == 1:                                    # in this thread, where the loop's --local runs its jobs
        begun = [begin(item) for item in submissions]
    else:
        with ThreadPoolExecutor(at_once) as pool:
            begun = list(pool.map(begin, submissions))
    if errors:
        raise errors[0]
    for item, job in zip(submissions, begun):
        if job is not None:
            queues[item.get("queue") or queue].append(job[0])
            made[item["stage"]] += 1
    counts["queues"] = dict(queues)
    if draining():
        left = {s: counts["submitted"][s] - made[s] for s in ("psf", "reference", "difference")}
        left["intake"] = counts["new"] - made["intake"]
        left["difference"] += counts["deferred_differences"]
        counts.update(submitted=made, draining=True, left=left,
                      drained=not any(made.values()) and not counts["deferred"]
                      and not any(counts["pending"].values()))
    else:
        counts["drained"] = (counts["new"] == 0 and not submissions and not counts.get("cut")
                             and not any(counts["pending"].values()))
    if unsent_sets is not None:
        unsent = unsent_sets()
        counts["held_sets"] = [{k: v for k, v in a.items() if k != "send"} for a in unsent if not a["send"]]
        counts["sets_unsent"] = [a["job"] for a in unsent if a["send"]]
    if checked is not None:
        counts["batch"] = checked
        with conn_factory() as conn:
            counts["attempts"] = attempts.report(attempts.run_entries(conn, run), (spot or {}).get("queue"))
    counts["rerun"] = sorted(rerunning)
    return {"run": run, "selection": selection.summary(), **counts}


#: The job states ``job wait`` waits for.
ENDED = ("published", "failed")


def wait(conn_factory: Callable[[], Any], jobs: list[int], batch: Any, timeout: float,
         interval: float = 30.0, sleep: Callable[[float], None] = time.sleep,
         clock: Callable[[], float] = time.monotonic) -> dict:
    """Block until every job of ``jobs`` is ``published`` or ``failed``, or ``timeout`` seconds pass.

    Each check first reconciles the jobs' runs with Batch (``batch``, a Batch
    client, or ``None`` for local jobs), so a container that died without its
    row recording it ends the wait as ``failed``, as a loop pass marks it; a
    ``failed`` row whose Batch job is still active (Batch's own retry) is not
    ended. Returns ``{"states": {job: state}, "ended": bool, "seconds"}``;
    ``NotFound`` names a job that does not exist.
    """
    started = clock()
    while True:
        with conn_factory() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT id, run, state FROM jobs WHERE id = ANY(%s)", (list(jobs),))
                rows = {r[0]: (r[1], r[2]) for r in cur.fetchall()}
            conn.commit()
            missing = sorted(set(jobs) - set(rows))
            if missing:
                raise NotFound(f"no job {', '.join(map(str, missing))}")
            retrying = set()
            if batch is not None:
                for run in sorted({run for run, state in rows.values() if state != "published"}):
                    retrying |= set(reconcile(conn, run, batch)["retrying"])
                with conn.cursor() as cur:
                    cur.execute("SELECT id, run, state FROM jobs WHERE id = ANY(%s)", (list(jobs),))
                    rows = {r[0]: (r[1], r[2]) for r in cur.fetchall()}
                conn.commit()
        states = {job: rows[job][1] for job in jobs}
        ended = all(state in ENDED and job not in retrying for job, state in states.items())
        seconds = round(clock() - started, 1)
        if ended or seconds >= timeout:
            return {"states": states, "ended": ended, "seconds": seconds}
        sleep(min(interval, max(0.0, timeout - seconds)))
