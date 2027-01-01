"""A run's account: what its inputs became and what was delivered, from the database alone.

``rapidpipe run account --run N`` prints it, and ``rapidpipe loop`` prints it
as its last line when it drains. It is the one routine look at a run: it
informs one decision, whether someone in operations needs to look at the run,
and it gives no verdict on the products' content. It reads ``jobs``,
``official``, ``l2files`` by job, ``diffimages`` and ``job_inputs`` through the
gate, and the jobs' manifests (``job_metrics``); it never reads a table
divided by sky, a file, the topic or Batch.

:func:`account` returns one dict:

- ``live``: whether the run holds its survey and dataset's live binding. A run
  that is not live publishes its rows unbound, which is what such a run is for
  (``job run`` and ``job wait`` exit 0 for it, ``reprocess`` chains by job): its jobs refused
  only for that (:data:`rapidpipe.foundation.publish.NOT_LIVE`) are counted
  ``unbound``, never as failures. Under the live run a refused binding is a
  failure whatever its reason.
- ``jobs``: per stage, the jobs by state (``launched``, ``running``,
  ``published``, ``failed``) with ``refused`` (published, its binding refused)
  and ``unbound`` counted apart from ``published``; and ``failures``, the
  failed and refused jobs grouped by stage and the start of their ``refusal``
  (:func:`refusal_group`), each group's count and one example job.
- ``completeness``, expected against recorded (:func:`completeness`):
  ``inputs``, every L2 key the run's published intake jobs wrote, counted by
  what it became (:data:`INPUT_OUTCOMES`); and ``differences``, every L2 key
  whose official difference is the run's, counted by what its packet set
  became (:data:`DIFFERENCE_OUTCOMES`). Each has up to :data:`EXAMPLES` keys
  of ``unaccounted``.
- ``generations``, only under ``[reference.generations] rule = "doubling"`` (:func:`by_generation`): ``images``, how
  many of the run's L2 files are searched, waiting for their generation, and not searched by reason; and how many
  ``tiles`` its dataset has, how many of them had generation n ``built``, have it as their ``newest``, or had it
  ``refused`` by the reference stage for its coverage.
- ``delivery``: the run's official packet sets, those ``sent`` (stamped), of
  them ``sent_by_sweep`` (``publish_kafka.late_sets``), and of the unstamped
  ones those ``held`` by the gate (``gate.decide_all``, inside the send
  window or past it), ``in_window`` (``publish_kafka.settling_sets`` the gate
  would send) and ``unsent_past_window`` (``publish_kafka.unpublished_sets``
  the gate would send), with up to :data:`EXAMPLES` jobs of the last two kinds.
- ``matches_not_run`` (:func:`matches_not_run`): each catalog a published
  packet job of the run lists in its manifest's ``packet.catalogs_failed``,
  with the count of such sets and one example job. A named catalog is matched
  best-effort, so such a set issued with that catalog's field null in every
  packet; the job's manifest gives the reason under ``packet.catalogs.<name>``.
- ``compared_with``: the earlier runs the next two parts compare against, the
  dataset's :data:`EARLIER_RUNS` most recent runs of lower id with a published
  job.
- ``quality``: per stage and ``job_metrics`` metric, the median over this
  run's published jobs and over the ``compared_with`` runs' published jobs of
  the stage, ``None`` when there is none. Numbers only: nothing here judges them.
- ``inputs_seen``: what the intake jobs' manifests record of each L2 file's
  origin (``romancal``, the calibration software version the file names;
  ``pixel_area_map`` and ``distortion``, the CRDS references the job used),
  each value of this run with its count of files and whether a
  ``compared_with`` run recorded it (``new`` when none did). ``None`` is a file that recorded none.
- ``attention``: plain reasons the run needs a person (:func:`attention`),
  and ``outstanding``: plain reasons its work is not finished
  (:func:`outstanding`).

:func:`exit_status` turns them into the verb's exit code: 1 when
``attention`` names anything, else 2 while anything is ``outstanding``, so a
caller asks again later, else 0.

Why an L2 key may have no difference, as the loop's planning
(:func:`rapidpipe.foundation.loop.plan`) decides and the database records:
the key is a reference epoch (its ``mjdobs`` before the run's ``[reference.selection]
before_mjd``), or no official reference covers its field and filter (the run's
reference job for it pending or failed, or none made: the loop held it, too few
frames or too little coverage, a reason a pass reports and nothing records),
or the run still has jobs pending, so a later pass plans it (``not_yet_planned``).
A key with an official reference, no difference job and nothing pending is
``no_difference``, not an error: the loop's ``--mjd`` or ``--dates`` window
keeps such a row from its difference and is recorded nowhere. A published
difference always has a source set bound with it (``empty_ok``), and every
official source set of the selection gets a packet job whose empty set is
valid, so a run difference with no packet set and nothing pending is
``unaccounted``.

Under the rule ``doubling`` (:mod:`rapidpipe.foundation.generations`) an image the rule does not search is
``not_searched``, whether or not it has its history difference, and that difference is ``history_only``: no packet
set is ever made of it. Every other key is counted as above, a searched image's history difference by the packet
set of its search. A difference refused because its reference covers too little of the frame
(``loop.coverage_refused``) is no failure: it is in its stage's ``short_of_coverage`` and not its ``failed``, a search
so refused leaves its image ``not_searched``, and a history so refused changes nothing. An image waiting for a generation is ``reference_outstanding`` or ``reference_failed`` by its
tile's reference jobs, though the tile has an earlier reference.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Mapping
from typing import Any

import psycopg2.extras

from rapidpipe.exitcodes import ExitCode
from rapidpipe.foundation import gate, generations, loop, publish_kafka
from rapidpipe.foundation.publish import NOT_LIVE

#: The most examples a category lists.
EXAMPLES = 10
#: How many of the dataset's earlier runs the quality medians and the input versions compare against:
#: the most recent ones with a published job. The read must not grow with a dataset's whole history,
#: and ``flight`` is one dataset for every program, for the life of the mission.
EARLIER_RUNS = 5
#: What an L2 key the run took in became, in the order the account reports them.
INPUT_OUTCOMES = ("difference_published", "difference_by_another_run", "difference_outstanding",
                  "difference_failed", "reference_epoch", "reference_outstanding", "reference_failed",
                  "reference_unbound", "no_reference", "not_yet_planned", "no_difference", "difference_unbound", "not_searched",
                  "intake_unbound", "intake_refused", "unaccounted")
#: What a run's published difference's packet set became.
DIFFERENCE_OUTCOMES = ("packet_set_published", "packet_set_by_another_run", "packet_outstanding",
                       "packet_failed", "packet_unbound", "history_only", "not_yet_planned", "unaccounted")
#: The manifest fields of an intake job that record its file's origin.
ORIGIN = {"romancal": ("provenance", "romancal"), "pixel_area_map": ("pixel_area_map", "name"),
          "distortion": ("wcs", "distortion")}


def refusal_group(refusal: str | None) -> str:
    """A refusal's group: its text up to the first colon, at most 80 characters, each number as ``N``.

    ``Batch FAILED: Essential container ...`` groups as ``Batch FAILED``, ``MissingReference:
    ...`` as ``MissingReference``, and ``job 812 loaded no sources rows ...`` with every other
    job's as ``job N loaded no sources rows ...``.
    """
    return re.sub(r"\d+", "N", (refusal or "no refusal recorded").split(":", 1)[0][:80])


def _unbound(job: dict, unbound: str | None) -> bool:
    """Whether ``job`` was published unbound only because its run is not live (``unbound`` its refusal)."""
    return unbound is not None and job["state"] == "published" and job.get("refusal") == unbound


def failed(job: dict, unbound: str | None) -> bool:
    """Whether ``job``'s end is a failure: it failed, or was published with its binding refused
    for any reason but its run's not being live (:func:`_unbound`)."""
    return job["state"] == "failed" or (
        job["state"] == "published" and bool(job.get("refusal")) and not _unbound(job, unbound))


def publication_failed(run: int, result: dict) -> bool:
    """:func:`failed` for a job just published here: ``result`` is what
    :func:`rapidpipe.foundation.publish.publish` returned for it, ``run`` its run."""
    unbound = NOT_LIVE.format(run=run) if result["live"] is False else None
    return failed({"state": "published", "refusal": result["refusal"]}, unbound)


def jobs_summary(jobs: list[dict], unbound: str | None = None) -> dict:
    """``jobs``' counts by stage and state, ``refused`` and ``unbound`` apart, and their failures grouped.

    Parameters
    ----------
    jobs : list of dict
        Each with ``id``, ``stage``, ``state`` and ``refusal``.
    unbound : str or None
        Under a run that is not live, the refusal of a job published unbound for that alone
        (:data:`rapidpipe.foundation.publish.NOT_LIVE`): such a job is ``unbound``, not a failure.

    Returns
    -------
    dict
        ``{"stages": {stage: {launched, running, published, failed, refused, unbound}}, "failures":
        [{"stage", "refusal", "jobs", "example"}]}``, the groups largest first. A stage with differences
        refused for their coverage (``loop.coverage_refused``) has them as ``short_of_coverage``, no failure.
    """
    stages: dict[str, Counter] = defaultdict(Counter)
    groups: dict[tuple[str, str], list[int]] = defaultdict(list)
    for job in jobs:
        if _unbound(job, unbound):
            stages[job["stage"]]["unbound"] += 1
            continue
        if loop.coverage_refused(job, "difference"):
            stages[job["stage"]]["short_of_coverage"] += 1
            continue
        refused = job["state"] == "published" and bool(job.get("refusal"))
        stages[job["stage"]]["refused" if refused else job["state"]] += 1
        if failed(job, unbound):
            groups[job["stage"], refusal_group(job.get("refusal"))].append(job["id"])
    states = ("launched", "running", "published", "failed", "refused", "unbound")
    return {"stages": {stage: {**dict.fromkeys(states, 0), **counts} for stage, counts in sorted(stages.items())},
            "failures": [{"stage": stage, "refusal": text, "jobs": len(ids), "example": min(ids)}
                         for (stage, text), ids in sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0]))]}


def _outcome(jobs: list[dict], unbound: str | None) -> str | None:
    """The run's jobs at one key: ``published`` (bound), else ``outstanding``, else ``unbound``
    (:func:`_unbound`), else ``failed``; ``None`` without one."""
    if any(j["state"] == "published" and not j.get("refusal") for j in jobs):
        return "published"
    if any(j["state"] in loop.PENDING for j in jobs):
        return "outstanding"
    if any(_unbound(j, unbound) for j in jobs):
        return "unbound"
    return "failed" if jobs else None


def completeness(jobs: list[dict], l2rows: list[dict], snap: Any, unbound: str | None = None,
                 searches: Mapping[tuple, generations.Search] | None = None) -> dict:
    """What each L2 key the run took in became, and each of its published differences' packet set.

    Pure: reads only its arguments.

    Parameters
    ----------
    jobs : list of dict
        The run's jobs: ``id``, ``stage``, ``state``, ``scope``, ``refusal``.
    l2rows : list of dict
        The ``l2files`` rows the run's published intake jobs wrote: ``expid``, ``sca``,
        ``fid``, ``field``, ``mjdobs``, ``job``.
    snap : loop.Snapshot
        The loop's snapshot of the run (its dataset's open bindings and the run's settings).
    unbound : str or None
        As for :func:`jobs_summary`: under a run that is not live, a job published unbound for
        that alone makes its key ``intake_unbound``, ``reference_unbound``, ``difference_unbound``
        or ``packet_unbound``, not a failure.
    searches : mapping or None
        What each image is searched against (:func:`rapidpipe.foundation.loop.image_searches`); none but under
        the rule ``doubling``.

    Returns
    -------
    dict
        ``{"inputs": {outcome: n, ..., "examples": [key]}, "differences": {...}}``, every
        outcome of :data:`INPUT_OUTCOMES` and :data:`DIFFERENCE_OUTCOMES` present, the
        examples up to :data:`EXAMPLES` ``unaccounted`` keys.
    """
    mine = {j["id"]: j for j in jobs}
    pending = any(j["state"] in loop.PENDING for j in jobs)
    at: dict[tuple, list[dict]] = defaultdict(list)
    for j in jobs:
        s = j["scope"] or {}
        if j["stage"] in ("difference", "packet") and {"expid", "sca", "fid"} <= s.keys():
            at[j["stage"], int(s["expid"]), int(s["sca"]), int(s["fid"])].append(j)
        elif j["stage"] == "reference" and {"field", "fid"} <= s.keys():
            at["reference", int(s["field"]), int(s["fid"])].append(j)
    bound = (snap.settings.get("reference") or {}).get("selection", {}).get("before_mjd")
    states = {k: s.state for k, s in (searches or {}).items()}

    rows: dict[tuple[int, int, int], list[dict]] = defaultdict(list)
    for r in l2rows:
        rows[int(r["expid"]), int(r["sca"]), int(r["fid"])].append(r)

    def input_outcome(key: tuple[int, int, int], written: list[dict]) -> str:
        if key not in snap.l2:
            if all(_unbound(mine.get(r["job"], {"state": None}), unbound) for r in written):
                return "intake_unbound"
            refused = all(mine.get(r["job"], {}).get("refusal") for r in written)
            return "intake_refused" if refused else "unaccounted"
        if states.get(key) == generations.NOT_SEARCHED:
            return "not_searched"
        official = snap.diffs.get(key)
        if official is not None:
            return "difference_published" if official in mine else "difference_by_another_run"
        done = _outcome(at["difference", *key], unbound)
        if done == "published":         # the run's bound difference, its binding since closed
            return "unaccounted"
        if done is not None:
            return f"difference_{done}"
        row = snap.l2[key]
        if bound is not None and row["mjdobs"] < float(bound):
            return "reference_epoch"
        field, fid = row["field"], key[2]
        waits = states.get(key) == generations.WAITS
        if waits or (field, fid) not in snap.refs:
            # An earlier generation's job, or one passed over for its coverage, says nothing of the one waited for.
            made = _outcome([j for j in at["reference", field, fid] if not waits or not (
                loop.coverage_refused(j) or j["state"] == "published" and not j.get("refusal"))], unbound)
            if made in ("outstanding", "failed", "unbound"):
                return f"reference_{made}"
            return "not_yet_planned" if pending else "no_reference"
        return "not_yet_planned" if pending else "no_difference"

    def difference_outcome(key: tuple[int, int, int]) -> str:
        official = snap.packets.get(key)
        if official is not None:
            return "packet_set_published" if official in mine else "packet_set_by_another_run"
        done = _outcome(at["packet", *key], unbound)
        if done in ("outstanding", "failed", "unbound"):
            return f"packet_{done}"
        if states.get(key) == generations.NOT_SEARCHED and done is None:
            return "history_only"
        return "not_yet_planned" if pending and done is None else "unaccounted"

    def tally(outcomes: tuple[str, ...], keyed: dict) -> dict:
        counts = Counter(keyed.values())
        return {**{o: counts[o] for o in outcomes},
                "examples": [{"expid": k[0], "sca": k[1], "fid": k[2]}
                             for k in sorted(k for k, o in keyed.items() if o == "unaccounted")[:EXAMPLES]]}

    inputs = {key: input_outcome(key, written) for key, written in rows.items()}
    differences = {key: difference_outcome(key) for key, job in snap.diffs.items() if job in mine}
    return {"inputs": tally(INPUT_OUTCOMES, inputs), "differences": tally(DIFFERENCE_OUTCOMES, differences)}


def by_generation(l2rows: list[dict], snap: Any, searches: Mapping[tuple, generations.Search]) -> dict:
    """The run's L2 files by what the rule ``doubling`` does with them, and its dataset's tiles by generation.

    Pure. ``searches`` and ``l2rows`` are :func:`completeness`'s. A file with no official row is in no count.
    """
    mine = {(int(r["expid"]), int(r["sca"]), int(r["fid"])) for r in l2rows}
    tiles = {(snap.l2[k]["field"], k[2]) for k in searches}
    counts: dict[str, Counter] = {"built": Counter(), "newest": Counter(), "refused": Counter()}
    for tile in tiles:
        made = snap.generations.get(tile, [])
        counts["built"].update({g.n for g in made if not g.refused})
        counts["newest"].update({g.n for g in made if g.official})
        counts["refused"].update({g.n for g in made if g.refused})
    return {"images": generations.tally(s for k, s in searches.items() if k in mine), "tiles": len(tiles),
            **{what: dict(sorted(of.items())) for what, of in counts.items()}}


def attention(report: dict) -> list[str]:
    """Plain reasons the run needs a person: failed or refused jobs, packet sets unsent past
    their send window, unaccounted keys, packet sets issued without a catalog match. Empty
    when there are none."""
    out = []
    for stage, counts in report["jobs"]["stages"].items():
        if counts["failed"] or counts["refused"]:
            out.append(f"{counts['failed']} {stage} jobs failed and {counts['refused']} were refused their binding")
    if report["delivery"]["unsent_past_window"]:
        out.append(f"{report['delivery']['unsent_past_window']} official packet sets are unsent past their "
                   "send window")
    if report["completeness"]["inputs"]["unaccounted"]:
        out.append(f"{report['completeness']['inputs']['unaccounted']} L2 files the run took in are unaccounted "
                   "for: no official L2 row, or a published difference no longer bound")
    if report["completeness"]["differences"]["unaccounted"]:
        out.append(f"{report['completeness']['differences']['unaccounted']} of the run's differences have no "
                   "packet set and no packet job pending, with nothing else pending to plan one")
    for row in report["matches_not_run"]:
        out.append(f"{row['sets']} packet sets issued without their {row['catalog']} match, which could not "
                   f"run (job {row['example']}'s manifest gives the reason)")
    return out


def outstanding(report: dict) -> list[str]:
    """Plain reasons the run's work is not finished: jobs launched or running, packet sets inside
    their send window. Empty when there are none."""
    out = []
    pending = sum(c["launched"] + c["running"] for c in report["jobs"]["stages"].values())
    if pending:
        out.append(f"{pending} jobs are launched or running")
    if report["delivery"]["in_window"]:
        out.append(f"{report['delivery']['in_window']} official packet sets are inside their send window")
    return out


def exit_status(report: dict) -> int:
    """1 when ``attention`` names anything, else 2 while anything is ``outstanding``, else 0."""
    if report["attention"]:
        return int(ExitCode.FAILURE)
    return int(ExitCode.INCOMPLETE if report["outstanding"] else ExitCode.SUCCESS)


def _rows(cur, sql: str, params=()) -> list[dict]:
    cur.execute(sql, params)
    return [dict(r) for r in cur.fetchall()]


def delivery(conn, run: int, settings: dict) -> dict:
    """The run's official packet sets: sent, held by the gate, inside their send window, unsent past it."""
    with conn.cursor() as cur:
        cur.execute("SELECT count(*), count(j.kafka_published_at) FROM jobs j JOIN official o"
                    " ON o.closed_at IS NULL AND o.product = 'packets' AND o.job = j.id"
                    " WHERE j.run = %s AND j.stage = 'packet'", (run,))
        official, sent = cur.fetchone()
    conn.commit()
    settling = publish_kafka.settling_sets(conn, run)
    due = publish_kafka.unpublished_sets(conn, run)
    answers = gate.decide_all(conn, settling + due, settings.get("gate"))
    held = sorted(j for j in settling + due if not answers.get(j, {"send": True})["send"])
    unsent = [j for j in due if j not in held]
    return {"official": official, "sent": sent, "sent_by_sweep": publish_kafka.late_sets(conn, run),
            "held": len(held), "in_window": len([j for j in settling if j not in held]),
            "unsent_past_window": len(unsent),
            "examples": {"held": held[:EXAMPLES], "unsent_past_window": unsent[:EXAMPLES]}}


def matches_not_run(cur, run: int) -> list[dict]:
    """Per catalog, the run's published packet sets that issued without its match: ``catalog``,
    ``sets`` and one ``example`` job, from the manifests' ``packet.catalogs_failed``."""
    return _rows(cur, "SELECT c.name AS catalog, count(*) AS sets, min(j.id) AS example FROM jobs j,"
                      " jsonb_array_elements_text(j.manifest -> 'packet' -> 'catalogs_failed') AS c(name)"
                      " WHERE j.run = %s AND j.stage = 'packet' AND j.state = 'published'"
                      " GROUP BY c.name ORDER BY c.name", (run,))


def earlier_runs(cur, run: int, dataset: str) -> list[int]:
    """The dataset's :data:`EARLIER_RUNS` most recent runs of lower id than ``run`` with a published job,
    newest first."""
    cur.execute("SELECT r.id FROM runs r WHERE r.dataset = %s AND r.id < %s AND EXISTS"
                " (SELECT 1 FROM jobs j WHERE j.run = r.id AND j.state = 'published')"
                " ORDER BY r.id DESC LIMIT %s", (dataset, run, EARLIER_RUNS))
    return [r["id"] for r in cur.fetchall()]


def quality(cur, run: int, earlier: list[int]) -> dict:
    """Per stage and metric, this run's median and the ``earlier`` runs' (``None`` without one)."""
    rows = _rows(cur, "SELECT stage, metric,"
                      " percentile_cont(0.5) WITHIN GROUP (ORDER BY value) FILTER (WHERE run = %(run)s) AS run,"
                      " count(*) FILTER (WHERE run = %(run)s) AS jobs,"
                      " percentile_cont(0.5) WITHIN GROUP (ORDER BY value) FILTER (WHERE run <> %(run)s) AS earlier,"
                      " count(*) FILTER (WHERE run <> %(run)s) AS earlier_jobs"
                      " FROM job_metrics WHERE run = ANY(%(runs)s) AND state = 'published'"
                      " GROUP BY stage, metric HAVING count(*) FILTER (WHERE run = %(run)s) > 0"
                      " ORDER BY stage, metric", {"run": run, "runs": [run, *earlier]})
    out: dict[str, dict] = defaultdict(dict)
    for r in rows:
        out[r["stage"]][r["metric"]] = {k: r[k] for k in ("run", "jobs", "earlier", "earlier_jobs")}
    return dict(out)


def inputs_seen(cur, run: int, earlier: list[int]) -> dict:
    """Per origin field of the intake manifests (:data:`ORIGIN`), this run's values, each with its
    count of files and whether an ``earlier`` run's intake jobs recorded it."""
    fields = ", ".join(f"j.manifest -> '{a}' ->> '{b}' AS {name}" for name, (a, b) in ORIGIN.items())
    rows = _rows(cur, f"SELECT j.run = %(run)s AS mine, {fields}, count(*) AS files FROM jobs j"
                      " WHERE j.run = ANY(%(runs)s) AND j.stage = 'intake' AND j.state = 'published' GROUP BY 1, " +
                      ", ".join(str(i + 2) for i in range(len(ORIGIN))), {"run": run, "runs": [run, *earlier]})
    out = {}
    for name in ORIGIN:
        earlier = {r[name] for r in rows if not r["mine"]}
        files: Counter = Counter()
        for r in rows:
            if r["mine"]:
                files[r[name]] += r["files"]
        out[name] = [{"value": value, "files": n, "new": value not in earlier}
                     for value, n in sorted(files.items(), key=lambda kv: (kv[0] is None, kv[0] or ""))]
    return out


def _live(cur, run: int) -> bool:
    """Whether ``run`` holds its survey and dataset's live binding."""
    return bool(_rows(cur, "SELECT 1 FROM official WHERE run = %s AND closed_at IS NULL LIMIT 1", (run,)))


def failures(conn, states: dict[int, str]) -> dict[int, str | None]:
    """The jobs whose end is a failure (:func:`failed`), each with its ``refusal``.

    ``states`` is each job's state as :func:`rapidpipe.foundation.loop.wait` returned it, so the
    answer is of the ends that wait saw.
    """
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        jobs = _rows(cur, "SELECT id, run, refusal FROM jobs WHERE id = ANY(%s) ORDER BY id", (list(states),))
        unbound = {run: None if _live(cur, run) else NOT_LIVE.format(run=run) for run in {j["run"] for j in jobs}}
    conn.commit()
    return {j["id"]: j["refusal"] for j in jobs if failed({**j, "state": states[j["id"]]}, unbound[j["run"]])}


def account(conn, run: int) -> dict:
    """The run's account, on one connection; see the module docstring for its parts.

    ``NotFound`` when the run does not exist (:func:`rapidpipe.foundation.loop.snapshot`).
    """
    snap = loop.snapshot(conn, run)
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        jobs = _rows(cur, "SELECT id, stage, state, scope, refusal FROM jobs WHERE run = %s ORDER BY id", (run,))
        intakes = [j["id"] for j in jobs if j["stage"] == "intake" and j["state"] == "published"]
        l2rows = _rows(cur, "SELECT expid, sca, fid, field, mjdobs, job FROM l2files WHERE job = ANY(%s)",
                       (intakes,))
        earlier = earlier_runs(cur, run, snap.dataset)
        metrics = quality(cur, run, earlier)
        seen = inputs_seen(cur, run, earlier)
        not_run = matches_not_run(cur, run)
        live = _live(cur, run)
    conn.commit()
    unbound = None if live else NOT_LIVE.format(run=run)
    searches = loop.image_searches(snap)
    report = {"run": run, "dataset": snap.dataset, "survey": snap.survey, "live": live,
              "jobs": jobs_summary(jobs, unbound), "completeness": completeness(jobs, l2rows, snap, unbound, searches),
              "delivery": delivery(conn, run, snap.settings), "matches_not_run": not_run,
              "compared_with": earlier, "quality": metrics,
              "inputs_seen": seen}
    if generations.rule_of(snap.settings) == generations.DOUBLING:
        report["generations"] = by_generation(l2rows, snap, searches)
    report["attention"] = attention(report)
    report["outstanding"] = outstanding(report)
    return report
