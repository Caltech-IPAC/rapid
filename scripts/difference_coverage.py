"""Map where a run, a dataset or a program has difference images, and where its difference jobs failed.

    scripts/difference_coverage.py (--run ID | --dataset NAME [--program ID]) --out DIR
        [--filter NAME ...] [--json]

Outside the pipeline, the companion of ``reference_coverage.py``, whose
scope, filter names and sky projection it shares: it reads the database
only, and writes only under ``DIR``.

``DIR/differences-<scope>-<filter>.png``, its scope ``run-<id>``,
``dataset-<name>`` or ``dataset-<name>-program-<id>``, is one filter on
the sky: the area under any difference image filled, from the
``diffimages`` corners; a red outline of each failed difference job's L2
frame; and each reference's mosaic outlined, solid when it is bound and
dashed when it is not. It is drawn on the tangent plane about the scope's
centre, so a scope across R.A. 0/360 is one piece.

The difference images are those of a run's jobs (``--run``) or a
dataset's official ones (``--dataset``), with ``--program`` those of that
program's exposures. The failed jobs are the run's, or those of every run
of the dataset, whose frame has no difference image in the scope: a frame
that failed and was then differenced by another job is filled, not
outlined, and counted as ``recovered``. A failed job's frame is the
``l2files`` row its job names as input; one that names none cannot be
drawn and is counted as ``unplaced``. ``--filter`` takes a filter's RAPID
name or its Roman one.

Stdout is the figures' paths, or under ``--json`` one record per filter
with its counts. The database is named as for every rapidpipe command.
"""

from __future__ import annotations

import json
import logging
import sys
from pathlib import Path

import numpy as np

from rapidpipe.exitcodes import ArgumentParser, ExitCode

sys.path.insert(0, str(Path(__file__).resolve().parent))
import reference_coverage as rc  # noqa: E402 - a sibling script, not a package

logger = logging.getLogger("difference_coverage")

#: The fill under a difference image, a failed job's outline and a reference's.
MADE, FAILED, REFERENCE = "#6aabf1", "#dc3c3d", "#3a3a3a"

CORNERS = "{t}.ra1, {t}.ra2, {t}.ra3, {t}.ra4, {t}.dec1, {t}.dec2, {t}.dec3, {t}.dec4"
OF_PROGRAM = ("EXISTS (SELECT 1 FROM exposures_official e WHERE e.dataset = {dataset} AND e.expid = {expid}"
              " AND e.program_id = %s)")
MADE_BY_RUN = ("SELECT d.expid, d.sca, d.fid, " + CORNERS.format(t="d")
               + " FROM diffimages d JOIN jobs j ON j.id = d.job WHERE j.run = %s")
MADE_OFFICIAL = ("SELECT d.expid, d.sca, d.fid, " + CORNERS.format(t="d")
                 + " FROM diffimages_official d WHERE d.dataset = %s")
FAILED_JOBS = (
    "SELECT j.id AS job, (j.scope ->> 'expid')::integer AS expid, (j.scope ->> 'sca')::integer AS sca,"
    " (j.scope ->> 'fid')::integer AS fid, " + CORNERS.format(t="l") +
    " FROM jobs j JOIN runs u ON u.id = j.run"
    " LEFT JOIN job_inputs i ON i.job = j.id AND i.kind = 'input' AND i.product = 'l2files'"
    " LEFT JOIN l2files l ON l.job = i.source_job AND l.dataset = u.dataset"
    " AND l.expid = (j.scope ->> 'expid')::integer AND l.sca = (j.scope ->> 'sca')::integer"
    " AND l.fid = (j.scope ->> 'fid')::integer"
    " WHERE j.stage = 'difference' AND j.state = 'failed' AND {where} ORDER BY j.id")


def _corners(row: dict) -> tuple[list[float], list[float]] | None:
    """Take a row's four corners out of it as ``(ras, decs)``; None when the row has none."""
    ras, decs = [row.pop(f"ra{i}") for i in (1, 2, 3, 4)], [row.pop(f"dec{i}") for i in (1, 2, 3, 4)]
    return None if ras[0] is None else ([float(v) for v in ras], [float(v) for v in decs])


def read_differences(cur, run: int | None, dataset: str, program: int | None) -> tuple[list[dict], list[dict]]:
    """Read a scope's difference images and its failed difference jobs, each with its frame's corners.

    Parameters
    ----------
    cur : psycopg2 cursor
        A cursor on the pipeline's database.
    run : int or None
        The run whose jobs are read; None for the dataset's official images and every run's failed jobs.
    dataset : str
        The scope's dataset.
    program : int or None
        Keep only the frames whose official exposure is of this program.

    Returns
    -------
    made : list of dict
        Per difference image: ``expid``, ``sca``, ``fid`` and ``corners``.
    failed : list of dict
        Per failed job: ``job``, ``expid``, ``sca``, ``fid`` and ``corners``, None when its L2 row is not found.
    """
    made_sql, where, params = (MADE_BY_RUN, "j.run = %s", [run]) if run is not None else (
        MADE_OFFICIAL, "u.dataset = %s", [dataset])
    made_params, failed_params = list(params), list(params)
    if program is not None:
        made_sql += " AND " + OF_PROGRAM.format(dataset="d.dataset", expid="d.expid")
        where += " AND " + OF_PROGRAM.format(dataset="u.dataset", expid="(j.scope ->> 'expid')::integer")
        made_params.append(program)
        failed_params.append(program)
    made = rc._dicts(cur, made_sql, made_params)
    failed = rc._dicts(cur, FAILED_JOBS.format(where=where), failed_params)
    for row in (*made, *failed):
        row["corners"] = _corners(row)
    return made, failed


def split_failed(made: list[dict], failed: list[dict]) -> tuple[list[dict], int, int]:
    """Keep the failed jobs to outline: those whose frame has no difference image and can be placed.

    Parameters
    ----------
    made, failed : list of dict
        :func:`read_differences`' rows, of one filter or of all.

    Returns
    -------
    outlined : list of dict
        The failed jobs whose frame has no difference image and has corners.
    recovered : int
        The failed jobs whose frame another job differenced.
    unplaced : int
        The failed jobs with no difference image and no corners.
    """
    done = {(r["expid"], r["sca"], r["fid"]) for r in made}
    still = [r for r in failed if (r["expid"], r["sca"], r["fid"]) not in done]
    outlined = [r for r in still if r["corners"] is not None]
    return outlined, len(failed) - len(still), len(still) - len(outlined)


def figure(made: list, failed: list, references: list[dict], title: str, path: Path) -> Path:
    """Draw one filter: the area under a difference image filled, failed frames and references outlined.

    Parameters
    ----------
    made : list of (ras, decs)
        The difference images' corners [deg].
    failed : list of (ras, decs)
        The failed jobs' frames' corners [deg].
    references : list of dict
        ``reference_coverage.reference_outline``'s, per reference.
    title : str
        The figure's title.
    path : pathlib.Path
        The PNG to write.

    Returns
    -------
    pathlib.Path
        ``path``.
    """
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.patheffects as effects
    import matplotlib.pyplot as plt
    from matplotlib.colors import ListedColormap
    from matplotlib.lines import Line2D
    from matplotlib.patches import Patch

    points = [*made, *failed, *(r["corners"] for r in references)]
    w, nx, ny = rc.overview_frame(np.concatenate([p[0] for p in points]), np.concatenate([p[1] for p in points]))
    depth, dropped = rc.depth_raster(w, nx, ny, made)
    if dropped:
        logger.warning("%s: %d difference images more than 90 degrees from the centre left out", path.name, dropped)
    scale = abs(float(w.wcs.cdelt[1]))
    extent = (0.5 * nx * scale, -0.5 * nx * scale, -0.5 * ny * scale, 0.5 * ny * scale)
    fig, ax = plt.subplots(figsize=(11.0, max(4.0, min(11.0, 9.5 * ny / nx + 1.5))), layout="constrained")
    ax.imshow(depth > 0, origin="lower", extent=extent, cmap=ListedColormap([rc.NO_COVERAGE, MADE]), vmin=0, vmax=1,
              interpolation="nearest")

    def outline(corners, **style):
        x, y = w.all_world2pix(np.asarray(corners[0]), np.asarray(corners[1]), 0)
        east, north = (0.5 * nx - 0.5 - x) * scale, (y - 0.5 * ny + 0.5) * scale
        ax.plot(np.append(east, east[0]), np.append(north, north[0]), **style)
        return east.mean(), north.mean()

    for reference in references:
        bound = reference["outcome"] == "bound"
        east, north = outline(reference["corners"], color=REFERENCE, linestyle="-" if bound else "--", linewidth=1.2)
        if len(references) <= 60:
            ax.text(east, north, str(reference["field"]), ha="center", va="center", fontsize=7, color="#0b0b0b",
                    path_effects=[effects.withStroke(linewidth=2.0, foreground="white")])
    for corners in failed:
        outline(corners, color=FAILED, linestyle="-", linewidth=1.0)
    ax.set(title=title, xlabel="east of centre [deg on the tangent plane]", ylabel="north of centre [deg]",
           aspect="equal", xlim=extent[:2], ylim=extent[2:])
    handles = [Patch(facecolor=MADE, label="difference image made"),
               Line2D([], [], color=FAILED, label="difference job failed, no image"),
               Line2D([], [], color=REFERENCE, label="reference: bound"),
               Line2D([], [], color=REFERENCE, linestyle="--", label="reference: not bound")]
    fig.legend(handles=handles, loc="outside lower center", ncols=4, fontsize=8, frameon=False)
    fig.savefig(path, dpi=120)
    plt.close(fig)
    return path


def build(made: list[dict], failed: list[dict], references: list[dict], filters: dict[int, str], scope: str,
          tag: str, out: Path) -> list[dict]:
    """Draw each filter's figure and return its counts.

    Parameters
    ----------
    made, failed : list of dict
        :func:`read_differences`' rows.
    references : list of dict
        The scope's reference jobs (``reference_coverage.read_scope``).
    filters : dict
        Filter id to name.
    scope, tag : str
        The scope as a title and as a file name carry it (``reference_coverage.scope_names``).
    out : pathlib.Path
        The directory the figures go under.

    Returns
    -------
    list of dict
        Per filter with a difference image or a failed job: ``filter``, ``made``, ``failed`` (outlined),
        ``recovered``, ``unplaced``, ``references`` and ``figure`` (None when nothing could be placed).
    """
    records = []
    for fid in sorted({r["fid"] for r in (*made, *failed)}):
        name = filters.get(fid, str(fid))
        of_filter = [r for r in made if r["fid"] == fid]
        outlined, recovered, unplaced = split_failed(of_filter, [r for r in failed if r["fid"] == fid])
        outlines = [rc.reference_outline(r) for r in references if r["fid"] == fid]
        record = {"filter": name, "made": len(of_filter), "failed": len(outlined), "recovered": recovered,
                  "unplaced": unplaced, "references": len(outlines), "figure": None}
        if of_filter or outlined:
            title = (f"{scope}, {name}: {len(of_filter)} difference images, {len(outlined)} failed jobs without one, "
                     f"{len(outlines)} references")
            record["figure"] = str(figure([r["corners"] for r in of_filter], [r["corners"] for r in outlined],
                                          outlines, title, out / f"differences-{tag}-{name}.png"))
        records.append(record)
    return records


def main(argv: list[str] | None = None) -> int:
    parser = ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--run", type=int, help="map this run's difference images and failed difference jobs")
    parser.add_argument("--dataset", help="map this dataset's official difference images")
    parser.add_argument("--program", type=int, help="with --dataset: the frames of this program's exposures")
    parser.add_argument("--out", type=Path, required=True, help="the directory the figures are written under")
    parser.add_argument("--filter", action="append", default=[],
                        help="a filter's RAPID or Roman name (R062 or F062); repeat for more (default: all)")
    parser.add_argument("--json", action="store_true", help="print one record per filter as JSON on stdout")
    args = parser.parse_args(argv)
    if (args.run is None) == (args.dataset is None):
        parser.error("name exactly one of --run and --dataset")
    if args.program is not None and args.dataset is None:
        parser.error("--program needs --dataset")
    from rapidpipe.db.connection import connect
    from rapidpipe.log import configure_root

    configure_root()
    with connect(application_name="difference_coverage") as conn, conn.cursor() as cur:
        try:
            references, dataset, _ = rc.read_scope(cur, args.run, args.dataset, args.program)
        except ValueError as exc:
            logger.error("%s", exc)
            return int(ExitCode.INPUT_REJECTED)
        filters = {int(r["fid"]): r["filter"] for r in rc._dicts(cur, "SELECT fid, filter FROM filters")}
        made, failed = read_differences(cur, args.run, dataset, args.program)
    wanted = rc.filter_ids(parser, args.filter, filters)
    if wanted is not None:
        made, failed = ([r for r in rows if r["fid"] in wanted] for rows in (made, failed))
    scope, tag = rc.scope_names(args.run, dataset, args.program)
    if args.run is not None:
        scope += f", dataset {dataset}"
    args.out.mkdir(parents=True, exist_ok=True)
    records = build(made, failed, references, filters, scope, tag, args.out)
    if args.json:
        print(json.dumps(records))
    else:
        for record in records:
            if record["figure"]:
                print(record["figure"])
    logger.info("%s: %d difference images, %d failed jobs without one (%d not placed), %d recovered", scope,
                len(made), sum(r["failed"] + r["unplaced"] for r in records), sum(r["unplaced"] for r in records),
                sum(r["recovered"] for r in records))
    return 0


if __name__ == "__main__":
    sys.exit(main())
