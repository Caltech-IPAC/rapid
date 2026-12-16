"""Report which references a run, a dataset or a program has, and how they cover the sky its L2 files do.

    scripts/reference_coverage.py (--run ID | --dataset NAME [--program ID]) --out DIR
        [--filter NAME ...] [--before-mjd MJD] [--no-maps | --max-maps N] [--json]

Outside the pipeline, like ``inspect_run.py``: it reads the database and
each reference's published coverage map, and writes only under ``DIR``.

The references are a run's reference jobs in every state (``--run``), or a
dataset's official references (``--dataset``), with ``--program`` those of
them that coadded an L2 row of that program. ``--filter`` takes a filter's
RAPID name or its Roman one (``R062`` or ``F062``); the report's names are
the RAPID ones, as the ``filters`` table has them. The bound is ``--before-mjd``
when given, else a reference's own run's ``[reference.selection]
before_mjd``; the overview's is the run's, or under ``--dataset`` the
dataset's live run's. With no bound every epoch counts.

``DIR/references.md`` is one row per reference: its job, outcome (bound,
refused, unbound, failed, or the job's state), grade, the frames it
coadded beside the candidates it could have, and the fraction of its
pixels at the run's ``min_coverage_depth`` or deeper, real and possible.
Under it, the fields that have a row to difference and no reference in
the report. ``--json`` prints the same records on stdout.

``--max-maps N`` reads the coverage map and draws the figure of the first
``N`` references only, in the table's order (field, filter, job), and
``--no-maps`` of none: a reference whose map is not read takes its real
fraction from its manifest's ``reference.coverage.measured``, blank when
the manifest has none.

``DIR/ref-run-<run>-<field>-<filter>-j<job>.png`` is one reference: its real coverage
map (awaicgen's, read from beside the mosaic) and its full possible depth
side by side on one depth scale. The possible depth replays the loop's
candidate pool from the ``l2files`` corners
(``rapidpipe.products.coverage``): the official rows of the filter before
the bound whose ``overlapfields`` meet a tile under the reference
(``"coverage"``) or list its field (``"nframes"``), all of them summed
with no stop at ``max_frames`` or ``max_coverage_fraction``, less the
frames that miss the footprint and those the manifest's
``reference.coverage.skipped`` names. It is an upper bound: it uses the
rows official today, does not replay the loop's ``--programs``, ``--stems``
or ``--mjd`` selection (``--program`` narrows it), counts a masked pixel as
covered and is sampled every ``COVERAGE_GRID_STEP`` pixels.

``DIR/overview-<scope>-<filter>.png``, its scope ``run-<id>``, ``dataset-<name>`` or
``dataset-<name>-program-<id>``, is the scope on the sky: the depth of every
L2 footprint before the bound, from the corners, with each reference's
mosaic outlined by outcome. It is drawn on the tangent plane about the
scope's centre, the mean of the positions' unit vectors, so a scope across
R.A. 0/360 is one piece; a frame more than 90 degrees from that centre
cannot be projected and is left out, counted in the log.

The database is named as for every rapidpipe command.
"""

from __future__ import annotations

import json
import logging
import math
import re
import sys
from pathlib import Path

import numpy as np

from rapidpipe.exitcodes import ArgumentParser, ExitCode
from rapidpipe.products import coverage
from rapidpipe.products.filters import rapid_filter_name

logger = logging.getLogger("reference_coverage")

#: The overview's longest side at most [pixels], and its finest pixel [deg] (the selection grid's step at 0.11 arcsec).
OVERVIEW_PIXELS, OVERVIEW_FINEST = 1400, coverage.COVERAGE_GRID_STEP * 0.11 / 3600.0
#: The depth scale: no coverage, then one hue light to dark.
NO_COVERAGE, DEPTH_RAMP = "#efefef", ("#cce3fd", "#6aabf1", "#2370cd", "#0e3d7e")
#: An outcome's outline on the overview: colour and line style, so colour never carries it alone.
OUTCOME_STYLE = {"bound": ("#0aac23", "-"), "refused": ("#f18a59", "--"), "unbound": ("#f18a59", ":"),
                 "failed": ("#dc3c3d", "-.")}
OTHER_STYLE = ("#5c5c5c", ":")

REFERENCES = """
SELECT j.id AS job, j.run, j.state, j.refusal, (j.scope ->> 'field')::integer AS field,
       (j.scope ->> 'fid')::integer AS fid, j.manifest -> 'reference' AS manifest,
       u.settings -> 'reference' AS settings, u.dataset, r.filename, r.status, r.infobits, r.nframes,
       r.cov5percent, m.medncov, m.mjdobsmin, m.mjdobsmax,
       EXISTS (SELECT 1 FROM official o WHERE o.closed_at IS NULL AND o.product = 'refimages'
               AND o.job = j.id) AS bound
FROM jobs j JOIN runs u ON u.id = j.run
LEFT JOIN refimages r ON r.job = j.id LEFT JOIN refimmeta m ON m.job = j.id
WHERE j.stage = 'reference' AND {where}
ORDER BY field, fid, j.id
"""
OFFICIAL = ("EXISTS (SELECT 1 FROM official o WHERE o.closed_at IS NULL AND o.product = 'refimages'"
            " AND o.job = j.id)")
OF_PROGRAM = ("EXISTS (SELECT 1 FROM refimimages i JOIN l2files l ON l.rid = i.rid"
              " JOIN exposures_official e ON e.dataset = l.dataset AND e.expid = l.expid"
              " WHERE i.job = j.id AND e.program_id = %s)")
L2_ROWS = """
SELECT l.rid, l.fid, l.field, l.mjdobs, l.overlapfields, l.ra0, l.dec0,
       l.ra1, l.ra2, l.ra3, l.ra4, l.dec1, l.dec2, l.dec3, l.dec4
FROM l2files_official l
LEFT JOIN exposures_official e ON e.dataset = l.dataset AND e.expid = l.expid
WHERE l.dataset = %s AND (%s::integer IS NULL OR e.program_id = %s)
"""
LIVE_BOUNDS = ("SELECT DISTINCT u.settings -> 'reference' -> 'selection' ->> 'before_mjd' FROM official o"
               " JOIN runs u ON u.id = o.run WHERE o.closed_at IS NULL AND o.dataset = %s")


def _dicts(cur, sql: str, params=()) -> list[dict]:
    """Run one query and return its rows as dicts by column name."""
    cur.execute(sql, params)
    names = [d[0] for d in cur.description]
    return [dict(zip(names, row)) for row in cur.fetchall()]


def read_scope(cur, run: int | None, dataset: str | None, program: int | None) -> tuple[list[dict], str, float | None]:
    """Read a scope's reference jobs, its dataset and the bound its overview takes.

    Parameters
    ----------
    cur : psycopg2 cursor
        A cursor on the pipeline's database.
    run : int or None
        The run whose reference jobs are reported, every state.
    dataset : str or None
        Without ``run``, the dataset whose official references are reported.
    program : int or None
        With ``dataset``, keep the references that coadded an L2 row of this program.

    Returns
    -------
    references : list of dict
        One per reference job (:data:`REFERENCES`' columns).
    dataset : str
        The scope's dataset.
    bound : float or None
        The run's ``before_mjd``, or the dataset's live run's when exactly one is set; else None.
    """
    if run is not None:
        found = _dicts(cur, "SELECT dataset, settings -> 'reference' -> 'selection' ->> 'before_mjd' AS bound"
                            " FROM runs WHERE id = %s", (run,))
        if not found:
            raise ValueError(f"no run {run}")
        bound = found[0]["bound"]
        return (_dicts(cur, REFERENCES.format(where="j.run = %s"), (run,)), found[0]["dataset"],
                None if bound is None else float(bound))
    where, params = f"u.dataset = %s AND {OFFICIAL}", [dataset]
    if program is not None:
        where, params = f"{where} AND {OF_PROGRAM}", [dataset, program]
    cur.execute(LIVE_BOUNDS, (dataset,))
    bounds = [r[0] for r in cur.fetchall()]
    bound = float(bounds[0]) if len(bounds) == 1 and bounds[0] is not None else None
    return _dicts(cur, REFERENCES.format(where=where), params), dataset, bound


def read_l2(cur, dataset: str, program: int | None) -> list[dict]:
    """Read a dataset's official L2 rows, of one program when given, each with its corners as ``(ras, decs)``.

    Parameters
    ----------
    cur : psycopg2 cursor
        A cursor on the pipeline's database.
    dataset : str
        The dataset.
    program : int or None
        Keep only the rows whose official exposure is of this program.

    Returns
    -------
    list of dict
        ``rid``, ``fid``, ``field``, ``mjdobs``, ``overlapfields``, ``ra0``, ``dec0`` and ``corners``.
    """
    rows = _dicts(cur, L2_ROWS, (dataset, program, program))
    for row in rows:
        row["corners"] = ([float(row.pop(f"ra{i}")) for i in (1, 2, 3, 4)],
                          [float(row.pop(f"dec{i}")) for i in (1, 2, 3, 4)])
    return rows


def outcome(reference: dict) -> str:
    """Name what became of a reference job: bound, refused, unbound, failed, or its state while it runs.

    Parameters
    ----------
    reference : dict
        A :data:`REFERENCES` row.

    Returns
    -------
    str
        ``"bound"`` (official now), ``"refused"`` (published, its binding refused), ``"unbound"``
        (published, not official now), ``"failed"``, or the job's state.
    """
    if reference["bound"]:
        return "bound"
    if reference["state"] == "published":
        return "refused" if reference["refusal"] else "unbound"
    return reference["state"]


def reference_bound(reference: dict, override: float | None) -> float | None:
    """A reference's bound: the override, else its own run's ``before_mjd``, else none.

    Parameters
    ----------
    reference : dict
        A :data:`REFERENCES` row.
    override : float or None
        ``--before-mjd``.

    Returns
    -------
    float or None
        The MJD its frames come before.
    """
    if override is not None:
        return override
    bound = reference["settings"]["selection"].get("before_mjd")
    return None if bound is None else float(bound)


def reference_frame(settings: dict, field: int):
    """Build a reference's mosaic WCS as the loop and the stage do, from its run's ``[reference]`` table.

    Parameters
    ----------
    settings : dict
        The run's ``[reference]`` table.
    field : int
        The reference's field (Roman tile).

    Returns
    -------
    w : astropy.wcs.WCS
        The mosaic's WCS.
    naxis1, naxis2 : int
        Its size [pixels].
    """
    mosaic = settings["mosaic"]
    centre = (coverage.tile_center(field) if mosaic.get("ra_center", "") == ""
              else (float(mosaic["ra_center"]), float(mosaic["dec_center"])))
    naxis1, naxis2 = int(mosaic["naxis1"]), int(mosaic["naxis2"])
    w = coverage.make_refimage_wcs(*centre, naxis1, naxis2, float(mosaic["cdelt1"]), float(mosaic["cdelt2"]),
                                   float(mosaic["rotation"]))
    return w, naxis1, naxis2


def reference_outline(reference: dict) -> dict:
    """Give a reference's mosaic footprint for an overview: its four corners, its outcome and its field.

    Parameters
    ----------
    reference : dict
        A :data:`REFERENCES` row.

    Returns
    -------
    dict
        ``corners`` (``(ras, decs)`` [deg], in order around the mosaic), ``outcome`` and ``field``.
    """
    w, naxis1, naxis2 = reference_frame(reference["settings"], reference["field"])
    sky = w.pixel_to_world([-0.5, naxis1 - 0.5, naxis1 - 0.5, -0.5], [-0.5, -0.5, naxis2 - 0.5, naxis2 - 0.5])
    return {"corners": (list(sky.ra.deg), list(sky.dec.deg)), "outcome": outcome(reference),
            "field": reference["field"]}


def possible_depth(reference: dict, l2: list[dict], bound: float | None) -> tuple[np.ndarray, int]:
    """Sum every frame a reference could have coadded, from the L2 corners, with no stop at a cap.

    Parameters
    ----------
    reference : dict
        A :data:`REFERENCES` row: its ``settings``, ``field``, ``fid`` and ``manifest``.
    l2 : list of dict
        The official L2 rows (:func:`read_l2`).
    bound : float or None
        Only rows with ``mjdobs`` before it are candidates; None admits every row.

    Returns
    -------
    depth : numpy.ndarray
        Frames over each point of the selection's sample grid of the mosaic.
    n_frames : int
        The candidates whose footprint meets the mosaic.
    """
    settings, field = reference["settings"], reference["field"]
    w, naxis1, naxis2 = reference_frame(settings, field)
    by_coverage = settings["selection"].get("selection_type", "nframes") == "coverage"
    tiles = set(coverage.reference_tiles(w, naxis1, naxis2)) if by_coverage else {field}
    skipped = set(((reference["manifest"] or {}).get("coverage") or {}).get("skipped", []))
    corners = [row["corners"] for row in l2
               if row["fid"] == reference["fid"] and (bound is None or row["mjdobs"] < bound)
               and tiles.intersection(row["overlapfields"]) and row["rid"] not in skipped]
    covering, depth = coverage.footprint_depth(w, naxis1, naxis2, corners)
    return depth, len(covering)


def scope_centre(ras, decs) -> tuple[float, float]:
    """The centre of sky positions as the mean of their unit vectors, so R.A. 0/360 does not split it.

    Parameters
    ----------
    ras, decs : sequence of float
        The positions [deg].

    Returns
    -------
    tuple of float
        ``(ra, dec)`` [deg], R.A. in [0, 360).
    """
    ra, dec = np.radians(np.asarray(ras, dtype=float)), np.radians(np.asarray(decs, dtype=float))
    x, y, z = (np.cos(dec) * np.cos(ra)).mean(), (np.cos(dec) * np.sin(ra)).mean(), np.sin(dec).mean()
    return float(np.degrees(np.arctan2(y, x)) % 360.0 % 360.0), float(np.degrees(np.arctan2(z, np.hypot(x, y))))


def _near(centre: tuple[float, float], ras: np.ndarray, decs: np.ndarray) -> np.ndarray:
    """Flag the positions within 90 degrees of ``centre``, the ones its tangent plane can hold."""
    ra0, dec0 = np.radians(centre[0]), np.radians(centre[1])
    ra, dec = np.radians(ras), np.radians(decs)
    return np.sin(dec0) * np.sin(dec) + np.cos(dec0) * np.cos(dec) * np.cos(ra - ra0) > 0.0


def overview_frame(ras, decs, max_pixels: int = OVERVIEW_PIXELS):
    """Build the tangent-plane WCS, about the positions' centre, of an image that holds them all.

    Parameters
    ----------
    ras, decs : sequence of float
        Every position the image must hold [deg].
    max_pixels : int
        The image's longest side at most.

    Returns
    -------
    w : astropy.wcs.WCS
        The image's WCS, north up and east left.
    nx, ny : int
        Its size [pixels].
    """
    ras, decs = np.asarray(ras, dtype=float), np.asarray(decs, dtype=float)
    centre = scope_centre(ras, decs)
    # A one-degree pixel with the centre at pixel -0.5: a pixel coordinate plus 0.5 is an offset in degrees.
    unit = coverage.make_refimage_wcs(*centre, 0, 0, -1.0, 1.0, 0.0)
    near = _near(centre, ras, decs)
    x, y = unit.all_world2pix(ras[near], decs[near], 0)
    half_x, half_y = (1.05 * float(np.max(np.abs(v + 0.5))) for v in (x, y))
    scale = max(2.0 * max(half_x, half_y) / max_pixels, OVERVIEW_FINEST)
    nx, ny = (max(1, math.ceil(2.0 * half / scale)) for half in (half_x, half_y))
    return coverage.make_refimage_wcs(*centre, nx, ny, -scale, scale, 0.0), nx, ny


def depth_raster(w, nx: int, ny: int, corners: list) -> tuple[np.ndarray, int]:
    """Count the footprints over each pixel of an image, each footprint from its four corners.

    Parameters
    ----------
    w : astropy.wcs.WCS
        The image's WCS.
    nx, ny : int
        Its size [pixels].
    corners : list of (ras, decs)
        Each footprint's four corners [deg], in order around it.

    Returns
    -------
    depth : numpy.ndarray
        Footprints over each pixel centre, shape ``(ny, nx)``.
    n_dropped : int
        The footprints with a corner the tangent plane cannot hold.
    """
    depth, dropped = np.zeros((ny, nx), dtype=np.int32), 0
    if not corners:
        return depth, dropped
    ras, decs = np.array([c[0] for c in corners], dtype=float), np.array([c[1] for c in corners], dtype=float)
    near = _near(tuple(float(v) for v in w.wcs.crval), ras, decs)
    xs, ys = w.all_world2pix(ras, decs, 0)
    for x, y, ok in zip(xs, ys, near.all(axis=1)):
        if not ok or not (np.isfinite(x).all() and np.isfinite(y).all()):
            dropped += 1
            continue
        x_lo, x_hi = max(0, math.floor(x.min())), min(nx, math.ceil(x.max()) + 1)
        y_lo, y_hi = max(0, math.floor(y.min())), min(ny, math.ceil(y.max()) + 1)
        if x_lo >= x_hi or y_lo >= y_hi:
            continue
        gx, gy = np.meshgrid(np.arange(x_lo, x_hi), np.arange(y_lo, y_hi))
        pos, neg = np.ones(gx.shape, dtype=bool), np.ones(gx.shape, dtype=bool)
        for i in range(4):
            j = (i + 1) % 4
            cross = (x[j] - x[i]) * (gy - y[i]) - (y[j] - y[i]) * (gx - x[i])
            pos &= cross >= 0.0
            neg &= cross <= 0.0
        depth[y_lo:y_hi, x_lo:x_hi] += pos | neg
    return depth, dropped


def missing_references(l2: list[dict], references: list[dict], bound: float | None) -> list[dict]:
    """List the fields and filters that have a row to difference and no reference in the report.

    Parameters
    ----------
    l2 : list of dict
        The scope's official L2 rows.
    references : list of dict
        The reported references.
    bound : float or None
        Rows at or after it are differenced, rows before it are a reference's; None makes every row both.

    Returns
    -------
    list of dict
        ``field``, ``fid``, ``n_to_difference`` and ``n_before_bound`` (the earlier rows whose
        ``overlapfields`` list the field), by field and filter.
    """
    have = {(r["field"], r["fid"]) for r in references}
    need: dict[tuple[int, int], int] = {}
    for row in l2:
        if bound is None or row["mjdobs"] >= bound:
            need[row["field"], row["fid"]] = need.get((row["field"], row["fid"]), 0) + 1
    return [{"field": field, "fid": fid, "n_to_difference": n,
             "n_before_bound": sum(1 for row in l2 if row["fid"] == fid and field in row["overlapfields"]
                                   and (bound is None or row["mjdobs"] < bound))}
            for (field, fid), n in sorted(need.items()) if (field, fid) not in have]


def _fmt(value) -> str:
    """One table cell: blank for none, four significant figures for a float."""
    if value is None:
        return ""
    return f"{value:.4g}" if isinstance(value, float) else str(value).replace("|", "/").replace("\n", " ")


COLUMNS = ("field", "filter", "job", "run", "outcome", "status", "infobits", "nframes", "n_possible",
           "cov5percent", "depth", "real_fraction", "possible_fraction", "medncov", "mjdobsmin", "mjdobsmax",
           "refusal")


def table(records: list[dict], missing: list[dict], title: str) -> str:
    """Render the report's Markdown: one row per reference, then the fields with no reference.

    Parameters
    ----------
    records : list of dict
        One per reference, :data:`COLUMNS`' keys.
    missing : list of dict
        :func:`missing_references`' rows, each with its ``filter`` name.
    title : str
        The report's heading.

    Returns
    -------
    str
        The Markdown text.
    """
    lines = [f"# {title}", "", "| " + " | ".join(COLUMNS) + " |", "|" + "---|" * len(COLUMNS)]
    lines += ["| " + " | ".join(_fmt(r.get(c)) for c in COLUMNS) + " |" for r in records]
    lines += ["", "## Fields with rows to difference and no reference here", ""]
    if not missing:
        return "\n".join(lines + ["None.", ""])
    lines += ["| field | filter | rows to difference | rows before the bound |", "|---|---|---|---|"]
    lines += [f"| {m['field']} | {m['filter']} | {m['n_to_difference']} | {m['n_before_bound']} |" for m in missing]
    return "\n".join(lines + [""])


def _depth_scale(deepest: int):
    """The shared depth scale to ``deepest``: grey for no coverage, then one blue ramp, in whole frames."""
    from matplotlib.colors import BoundaryNorm, LinearSegmentedColormap, ListedColormap

    deepest = max(1, int(deepest))
    ramp = LinearSegmentedColormap.from_list("depth", DEPTH_RAMP)
    steps = [ramp(i / max(1, deepest - 1)) for i in range(deepest)]
    return ListedColormap([NO_COVERAGE, *steps]), BoundaryNorm(np.arange(-0.5, deepest + 1.0), deepest + 1)


def reference_figure(record: dict, real: np.ndarray | None, possible: np.ndarray, extent: tuple,
                     labels: tuple[str, str], path: Path) -> Path:
    """Draw one reference's real coverage map and its full possible depth side by side on one scale.

    Parameters
    ----------
    record : dict
        The reference's table record, for the titles.
    real : numpy.ndarray or None
        Its coverage map; None when the job published none, and the panel says so.
    possible : numpy.ndarray
        Its possible depth on the sample grid.
    extent : tuple of float
        Both panels' ``(left, right, bottom, top)`` [arcmin from the mosaic's centre].
    labels : tuple of str
        The x and y axis labels.
    path : pathlib.Path
        The PNG to write.

    Returns
    -------
    pathlib.Path
        ``path``.
    """
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import matplotlib.ticker

    deepest = max(int(possible.max(initial=0)), int(np.nanmax(real)) if real is not None and real.size else 0)
    cmap, norm = _depth_scale(deepest)
    fig, axes = plt.subplots(1, 2, figsize=(13.0, 6.6), sharex=True, sharey=True, layout="constrained")
    panels = ((real, "Real coverage: none published" if real is None else
               f"Real coverage: {_fmt(record['nframes'])} frames, "
               f"{_fmt(record['real_fraction'])} at depth {_fmt(record['depth'])}+"),
              (possible, f"Possible coverage: {record['n_possible']} frames, "
                         f"{_fmt(record['possible_fraction'])} at depth {_fmt(record['depth'])}+"))
    image = None
    for ax, (data, name) in zip(axes, panels):
        if data is None:
            ax.text(0.5, 0.5, "no coverage map published", transform=ax.transAxes, ha="center", va="center")
            ax.set_facecolor(NO_COVERAGE)
        else:
            image = ax.imshow(np.nan_to_num(data), origin="lower", extent=extent, cmap=cmap, norm=norm,
                              interpolation="nearest")
        ax.set(xlim=extent[:2], ylim=extent[2:], xlabel=labels[0])
        ax.set_title(name, fontsize=10)
        ax.set_box_aspect(abs((extent[3] - extent[2]) / (extent[1] - extent[0])))
    axes[0].set_ylabel(labels[1])
    bar = fig.colorbar(image, ax=axes, shrink=0.85, pad=0.02, label="frames per pixel")
    bar.locator = matplotlib.ticker.MaxNLocator(integer=True, nbins=12)
    bar.update_ticks()
    fig.suptitle(f"Reference field {record['field']} {record['filter']}, job {record['job']} (run {record['run']}): "
                 f"{record['outcome']}, frames before {record['bound_text']}")
    fig.savefig(path, dpi=110)
    plt.close(fig)
    return path


def overview_figure(depth: np.ndarray, w, outlines: list[dict], title: str, path: Path) -> Path:
    """Draw the scope's L2 depth on the sky with each reference's mosaic outlined by its outcome.

    Parameters
    ----------
    depth : numpy.ndarray
        :func:`depth_raster`'s image.
    w : astropy.wcs.WCS
        Its WCS.
    outlines : list of dict
        Per reference: ``corners`` (its mosaic's, ``(ras, decs)``), ``outcome`` and ``field``.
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
    import matplotlib.ticker
    from matplotlib.lines import Line2D

    ny, nx = depth.shape
    scale = abs(float(w.wcs.cdelt[1]))
    extent = (0.5 * nx * scale, -0.5 * nx * scale, -0.5 * ny * scale, 0.5 * ny * scale)
    cmap, norm = _depth_scale(int(depth.max(initial=0)))
    fig, ax = plt.subplots(figsize=(11.0, max(4.0, min(11.0, 9.5 * ny / nx + 1.5))), layout="constrained")
    image = ax.imshow(depth, origin="lower", extent=extent, cmap=cmap, norm=norm, interpolation="nearest")
    seen = {}
    for outline in outlines:
        x, y = w.all_world2pix(np.asarray(outline["corners"][0]), np.asarray(outline["corners"][1]), 0)
        east, north = (0.5 * nx - 0.5 - x) * scale, (y - 0.5 * ny + 0.5) * scale
        colour, style = OUTCOME_STYLE.get(outline["outcome"], OTHER_STYLE)
        ax.plot(np.append(east, east[0]), np.append(north, north[0]), color=colour, linestyle=style, linewidth=1.6)
        seen[outline["outcome"]] = (colour, style)
        if len(outlines) <= 60:
            ax.text(east.mean(), north.mean(), str(outline["field"]), ha="center", va="center", fontsize=7,
                    color="#0b0b0b", path_effects=[effects.withStroke(linewidth=2.0, foreground="white")])
    ax.set(title=title, xlabel="east of centre [deg on the tangent plane]", ylabel="north of centre [deg]",
           aspect="equal")
    if seen:
        ax.legend(handles=[Line2D([], [], color=c, linestyle=s, label=f"reference: {name}")
                           for name, (c, s) in sorted(seen.items())], loc="upper right", fontsize=8)
    bar = fig.colorbar(image, ax=ax, shrink=0.85, pad=0.02, label="L2 frames per pixel")
    bar.locator = matplotlib.ticker.MaxNLocator(integer=True, nbins=12)
    bar.update_ticks()
    fig.savefig(path, dpi=120)
    plt.close(fig)
    return path


def coverage_map_url(reference: dict) -> str | None:
    """Name a reference's coverage map: awaicgen's file beside the mosaic, or None when none was published."""
    if not reference["filename"]:
        return None
    return (reference["filename"].rsplit("/", 1)[0] + "/"
            + reference["settings"]["awaicgen"]["awaicgen_output_mosaic_cov_map_file"])


def build(references: list[dict], l2: list[dict], filters: dict[int, str], override: float | None,
          overview_bound: float | None, out: Path, maps: bool,
          tag: str, max_maps: int | None = None) -> tuple[list[dict], list[dict], list[Path]]:
    """Measure every reference, draw the figures and return the report's records.

    Parameters
    ----------
    references : list of dict
        The scope's reference jobs (:func:`read_scope`).
    l2 : list of dict
        The scope's official L2 rows (:func:`read_l2`).
    filters : dict
        Filter id to name.
    override : float or None
        ``--before-mjd``.
    overview_bound : float or None
        The bound of the overview and of the missing-reference list.
    out : pathlib.Path
        The directory the figures go under.
    maps : bool
        Whether to read the coverage maps and draw the per-reference figures.
    max_maps : int or None
        Read the map and draw the figure of the first this many references only; None for all.
    tag : str
        The scope as the overviews' file names carry it, ``run-<id>`` or ``dataset-<name>``.

    Returns
    -------
    records : list of dict
        One per reference, :data:`COLUMNS`' keys.
    missing : list of dict
        :func:`missing_references`' rows with their ``filter`` name.
    figures : list of pathlib.Path
        The PNGs written.
    """
    from astropy.io import fits

    from rapidpipe.foundation.prefix import discard, get

    records, outlines, figures = [], {}, []
    for index, reference in enumerate(references):
        drawn = maps and (max_maps is None or index < max_maps)
        settings, bound = reference["settings"], reference_bound(reference, override)
        w, naxis1, naxis2 = reference_frame(settings, reference["field"])
        depth_at = float(settings["selection"].get("min_coverage_depth", 1))
        possible, n_possible = possible_depth(reference, l2, bound)
        measured = ((reference["manifest"] or {}).get("coverage") or {}).get("measured")
        real, url = None, coverage_map_url(reference) if drawn else None
        if url is not None:
            try:
                path = get(url)
                real = np.array(fits.getdata(path, 0), dtype=float)
                discard(path)
                measured = coverage.coverage_fraction(real, depth_at)
            except Exception as exc:  # noqa: BLE001 -- a missing or unreadable map is reported, not fatal
                logger.warning("job %s: coverage map %s not read: %r", reference["job"], url, exc)
        record = {**{k: reference[k] for k in ("field", "job", "run", "status", "infobits", "nframes",
                                               "cov5percent", "medncov", "mjdobsmin", "mjdobsmax", "refusal")},
                  "filter": filters.get(reference["fid"], str(reference["fid"])), "outcome": outcome(reference),
                  "n_possible": n_possible, "depth": depth_at, "real_fraction": measured,
                  "possible_fraction": coverage.coverage_fraction(possible, depth_at),
                  "bound_text": "any date (no bound)" if bound is None else f"MJD {bound:g}"}
        records.append(record)
        outlines.setdefault(reference["fid"], []).append(reference_outline(reference))
        if drawn:
            half_x, half_y = (0.5 * n * float(c) * 60.0 for n, c in zip((naxis1, naxis2), w.wcs.cdelt))
            # A mosaic north up and east left is labelled on the sky; any other by its own axes.
            on_sky = float(settings["mosaic"]["rotation"]) == 0.0 and half_x < 0.0 < half_y
            labels = (("east of centre [arcmin]", "north of centre [arcmin]") if on_sky
                      else ("mosaic x from centre [arcmin]", "mosaic y from centre [arcmin]"))
            extent = ((-half_x, half_x, -half_y, half_y) if on_sky
                      else (-abs(half_x), abs(half_x), -abs(half_y), abs(half_y)))
            name = f"ref-run-{record['run']}-{record['field']}-{record['filter']}-j{record['job']}.png"
            figures.append(reference_figure(record, real, possible, extent, labels, out / name))
    bound_text = "any date (no bound)" if overview_bound is None else f"MJD {overview_bound:g}"
    for fid in sorted({r["fid"] for r in l2} | set(outlines)):
        corners = [r["corners"] for r in l2
                   if r["fid"] == fid and (overview_bound is None or r["mjdobs"] < overview_bound)]
        marked = outlines.get(fid, [])
        points = corners + [o["corners"] for o in marked]
        if not points:
            continue
        w, nx, ny = overview_frame(np.concatenate([p[0] for p in points]), np.concatenate([p[1] for p in points]))
        depth, dropped = depth_raster(w, nx, ny, corners)
        name = filters.get(fid, str(fid))
        if dropped:
            logger.warning("filter %s: %d L2 frames more than 90 degrees from the centre left out", name, dropped)
        title = f"{name}: {len(corners) - dropped} L2 frames before {bound_text}, {len(marked)} references"
        figures.append(overview_figure(depth, w, marked, title, out / f"overview-{tag}-{name}.png"))
    missing = [{**m, "filter": filters.get(m["fid"], str(m["fid"]))}
               for m in missing_references(l2, references, overview_bound)]
    return records, missing, figures


def filter_ids(parser, names: list[str], filters: dict[int, str]) -> set[int] | None:
    """Resolve ``--filter``'s names, RAPID or Roman, to filter ids; an unknown name is a usage error.

    Parameters
    ----------
    parser : argparse.ArgumentParser
        The command's parser, for the usage error.
    names : list of str
        The names given.
    filters : dict
        Filter id to RAPID name, the ``filters`` table.

    Returns
    -------
    set of int or None
        The named filters' ids; None when no name was given, for every filter.
    """
    named = {rapid_filter_name(name) for name in names}
    unknown = sorted(named - set(filters.values()))
    if unknown:
        parser.error(f"--filter {unknown}: not one of {sorted(filters.values())}, in the RAPID or the Roman spelling")
    return {fid for fid, name in filters.items() if name in named} if named else None


def scope_names(run: int | None, dataset: str, program: int | None) -> tuple[str, str]:
    """Name a scope for a title and for a file name.

    Parameters
    ----------
    run : int or None
        The run, when the scope is one.
    dataset : str
        The scope's dataset.
    program : int or None
        The program a dataset's scope is narrowed to.

    Returns
    -------
    scope : str
        ``"run 12"``, ``"dataset D"`` or ``"dataset D, program 7"``.
    tag : str
        ``"run-12"``, ``"dataset-D"`` or ``"dataset-D-program-7"``, the dataset's unsafe characters as ``_``.
    """
    if run is not None:
        return f"run {run}", f"run-{run}"
    of_program = ("", "") if program is None else (f", program {program}", f"-program-{program}")
    return f"dataset {dataset}{of_program[0]}", "dataset-" + re.sub(r"[^A-Za-z0-9._-]+", "_", dataset) + of_program[1]


def main(argv: list[str] | None = None) -> int:
    parser = ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--run", type=int, help="report this run's reference jobs, every state")
    parser.add_argument("--dataset", help="report this dataset's official references")
    parser.add_argument("--program", type=int, help="with --dataset: the references and L2 rows of this program")
    parser.add_argument("--out", type=Path, required=True, help="the directory the report is written under")
    parser.add_argument("--filter", action="append", default=[],
                        help="a filter's RAPID or Roman name (R062 or F062); repeat for more (default: all)")
    parser.add_argument("--before-mjd", type=float, help="the bound, over the runs' own before_mjd")
    which = parser.add_mutually_exclusive_group()
    which.add_argument("--no-maps", action="store_true", help="read no coverage map and draw no per-reference figure")
    which.add_argument("--max-maps", type=int, metavar="N",
                         help="read the map and draw the figure of the first N references, by field, filter and job")
    parser.add_argument("--json", action="store_true", help="print the records as JSON on stdout")
    args = parser.parse_args(argv)
    if (args.run is None) == (args.dataset is None):
        parser.error("name exactly one of --run and --dataset")
    if args.program is not None and args.dataset is None:
        parser.error("--program needs --dataset")
    if args.max_maps is not None and args.max_maps < 0:
        parser.error("--max-maps is a count, not negative")
    from rapidpipe.db.connection import connect
    from rapidpipe.log import configure_root

    configure_root()
    with connect(application_name="reference_coverage") as conn, conn.cursor() as cur:
        try:
            references, dataset, bound = read_scope(cur, args.run, args.dataset, args.program)
        except ValueError as exc:
            logger.error("%s", exc)
            return int(ExitCode.INPUT_REJECTED)
        filters = {int(r["fid"]): r["filter"] for r in _dicts(cur, "SELECT fid, filter FROM filters")}
        l2 = read_l2(cur, dataset, args.program)
    wanted = filter_ids(parser, args.filter, filters)
    if wanted is not None:
        references = [r for r in references if r["fid"] in wanted]
        l2 = [r for r in l2 if r["fid"] in wanted]
    overview_bound = args.before_mjd if args.before_mjd is not None else bound
    scope, tag = scope_names(args.run, dataset, args.program)
    args.out.mkdir(parents=True, exist_ok=True)
    records, missing, figures = build(references, l2, filters, args.before_mjd, overview_bound, args.out,
                                      not args.no_maps, tag, args.max_maps)
    report = args.out / "references.md"
    report.write_text(table(records, missing, f"References of {scope}"))
    if args.json:
        print(json.dumps({"references": records, "missing": missing, "figures": [str(p) for p in figures]}))
    else:
        for path in (report, *figures):
            print(path)
    logger.info("%s: %d references (%d bound), %d fields without one, %d figures", scope, len(records),
                sum(1 for r in records if r["outcome"] == "bound"), len(missing), len(figures))
    return 0


if __name__ == "__main__":
    sys.exit(main())
