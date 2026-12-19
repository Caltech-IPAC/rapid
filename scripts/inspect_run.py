"""Render one run's quality numbers: a Markdown table per stage and a sampled gallery.

    scripts/inspect_run.py --run <id> --out DIR [--no-gallery]

Outside the pipeline, like ``validate_run.py``: it reads the database's
``job_metrics`` view (one row per job and metric, from the jobs'
manifests) and, for the gallery, the difference jobs' published images;
it writes only under ``DIR``. ``DIR/run-<id>.md`` holds one table per
stage: a row per job (its epoch or field), a column per metric, then the
run's median row and, under it, each row's deviation from that median
(value minus median). The gallery is one PNG per sampled difference job,
``DIR/run-<id>-difference-<job>.png``: the full-frame difference
thumbnail and, for up to eight of the job's residual stars
(``difference.residual_stars`` in its manifest, the stars the core and
ring fractions are measured on; when the job measured no reference PSF and
so lists none, the kept sources of highest S/N instead), science, reference and difference
cutouts, the difference divided by its star's reference flux (5 px
aperture less the 8 to 12 px annulus median, the core fraction's) and
shown at ±:data:`FLUX_STRETCH` per pixel, so every star's residual
pattern is seen at the scale the core and ring fractions measure it. The sample is the first and last epoch of the run by
``mjdobs`` (the difference's ``jd``; the ``expid`` is a serial that carries no meaning)
and every epoch whose ``n_sources_snr_gt20`` is more than twice the run's
median, of the jobs that published a difference image: run 17's hand-made pictures (rapid_docs measurements.md) made by code, not every job.
A difference job's row is labelled by its epoch's id and SCA, the gallery's title by the id and
the exposure's name beside it; an intake job's by its file.

``check_run.sh`` runs it first, so the numbers are read as soon as a run
drains. The database is named as for every rapidpipe command.
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path

#: A gallery's residual-star cutouts, at most; their half width, px; the thumbnail's block, px.
GALLERY_STARS, CUTOUT_HALF, THUMB_BLOCK = 8, 15, 8
#: The difference cutout's stretch, a fraction of its star's flux per pixel: a +0.006 core
#: fraction over the 2.5 px core's 20 pixels is 3e-4 per pixel; ±1e-3 saturated the cores,
#: ±3e-3 shows the core and the spikes at once (PR 373's gallery).
FLUX_STRETCH = 3e-3
#: Files beside a difference image that the gallery reads, by their plain names: each is read
#: under the name its difference job published, plain or gzipped (the packet stage's ``neighbour``).
SCIENCE, REFERENCE = "bkg_subbed_science_image.fits", "awaicgen_output_mosaic_image_resampled_gainmatched.fits"

QUERY = ("SELECT m.job, m.stage, m.expid, m.sca, m.fid, m.field, m.file, m.metric, m.value, d.jd,"
         " d.filename AS image FROM job_metrics m"
         " LEFT JOIN diffimages d ON d.job = m.job WHERE m.run = %s ORDER BY m.stage, m.job, m.metric")


def label(row: dict) -> str:
    """A job's row label: its epoch (an image's id and SCA), its field, or its file (an intake's, whose
    scope carries the exposure's id too), from its scope columns."""
    if row["expid"] is not None and row["sca"] is not None:
        return f"{row['expid']} sca {row['sca']}"
    if row["field"] is not None:
        return f"field {row['field']}"
    return row["file"] or ""


def by_stage(rows: list[dict]) -> dict[str, dict[int, dict]]:
    """``job_metrics`` rows grouped: per stage, per job, its ``label`` and its metric ``values``."""
    out: dict[str, dict[int, dict]] = defaultdict(dict)
    for r in rows:
        job = out[r["stage"]].setdefault(r["job"], {"label": label(r), "values": {}})
        job["values"][r["metric"]] = r["value"]
    return out


def tables(rows: list[dict]) -> dict[str, str]:
    """One Markdown table per stage from ``job_metrics`` rows."""
    out = {}
    for stage, jobs in by_stage(rows).items():
        metrics = sorted({m for j in jobs.values() for m in j["values"]})
        median = {m: statistics.median(v) for m in metrics
                  if (v := [j["values"][m] for j in jobs.values() if m in j["values"]])}
        lines = ["| job | scope | " + " | ".join(metrics) + " |",
                 "|---|---|" + "---|" * len(metrics)]
        for job, j in sorted(jobs.items(), key=lambda kv: kv[1]["label"]):
            lines.append(f"| {job} | {j['label']} | "
                         + " | ".join(_fmt(j["values"].get(m)) for m in metrics) + " |")
        lines.append("| median | | " + " | ".join(_fmt(median.get(m)) for m in metrics) + " |")
        for job, j in sorted(jobs.items(), key=lambda kv: kv[1]["label"]):
            lines.append(f"| {job} − median | {j['label']} | " + " | ".join(
                _fmt(j["values"][m] - median[m], signed=True) if m in j["values"] else ""
                for m in metrics) + " |")
        out[stage] = "\n".join(lines)
    return out


def sample(rows: list[dict]) -> list[int]:
    """The difference jobs the gallery renders: first and last by ``jd`` (the difference's epoch), and the
    bright outliers, among those with a difference image (a failed job's manifest has metrics and no image)."""
    diffs = {}
    for r in rows:
        if r["stage"] == "difference" and r.get("image"):
            diffs.setdefault(r["job"], {"jd": r.get("jd")})
            diffs[r["job"]][r["metric"]] = r["value"]
    if not diffs:
        return []
    order = sorted(diffs, key=lambda j: (diffs[j]["jd"] or 0, j))
    chosen = {order[0], order[-1]}
    bright = [d["n_sources_snr_gt20"] for d in diffs.values() if "n_sources_snr_gt20" in d]
    if bright:
        median = statistics.median(bright)
        chosen |= {j for j, d in diffs.items() if d.get("n_sources_snr_gt20", 0) > 2 * median}
    return sorted(chosen, key=order.index)


def _fmt(value, signed: bool = False) -> str:
    if value is None:
        return ""
    if float(value).is_integer() and abs(value) >= 10:
        return f"{value:+.0f}" if signed else f"{value:.0f}"
    return f"{value:+.4g}" if signed else f"{value:.4g}"


def thumbnail(image, block: int = THUMB_BLOCK):
    """The largest-magnitude pixel of each ``block x block`` block (run 17's thumbnail)."""
    import numpy as np

    ny, nx = (s // block * block for s in image.shape)
    flat = (np.nan_to_num(image[:ny, :nx]).reshape(ny // block, block, nx // block, block)
            .transpose(0, 2, 1, 3).reshape(ny // block, nx // block, block * block))
    return np.take_along_axis(flat, np.abs(flat).argmax(-1)[..., None], -1)[..., 0]


def star_flux(cut) -> float:
    """A centred cutout's star flux: within 5 px less the 8 to 12 px annulus median (the core fraction's)."""
    import numpy as np

    from rapidpipe.science.difference.metrics import APERTURE_PX, SKY_ANNULUS_PX

    centre = (cut.shape[0] - 1) / 2
    rows, cols = np.indices(cut.shape)
    r = np.hypot(cols - centre, rows - centre)
    sky = np.nanmedian(cut[(r >= SKY_ANNULUS_PX[0]) & (r < SKY_ANNULUS_PX[1])])
    return float(np.nansum((cut - sky)[r < APERTURE_PX]))


def cutout_stars(residual: list[dict] | None, kept: list[tuple[float, float, float]],
                 shape: tuple[int, int]) -> tuple[list[dict], str]:
    """The gallery's cutout positions (zero-based ``x``, ``y``) and what they are.

    The job's residual stars when its manifest lists any; else the kept sources
    (``kept``: the ``sources`` rows' one-based ``xfit``, ``yfit`` and S/N) of highest
    S/N whose cutout lies inside the image, at most :data:`GALLERY_STARS`.
    """
    if residual:
        return residual[:GALLERY_STARS], "residual stars"
    ny, nx = shape
    chosen = []
    for x, y, snr in sorted(kept, key=lambda k: -k[2]):
        x, y = x - 1, y - 1
        if CUTOUT_HALF <= round(x) < nx - CUTOUT_HALF and CUTOUT_HALF <= round(y) < ny - CUTOUT_HALF:
            chosen.append({"x": x, "y": y, "snr": snr})
        if len(chosen) == GALLERY_STARS:
            break
    return chosen, "kept sources of highest S/N (no residual stars listed)"


def gallery(cur, run: int, job: int, out: Path) -> Path:
    """Render one difference job's PNG; return its path."""
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    import numpy as np
    from astropy.io import fits

    from rapidpipe.foundation.prefix import discard, get
    from rapidpipe.stages.packet import neighbour

    def image(url):
        path = get(url)
        data = fits.getdata(path, 0).astype(float)
        discard(path)
        return data

    cur.execute("SELECT d.filename, j.manifest -> 'difference' -> 'residual_stars', d.expid, x.name,"
                " j.manifest #> '{difference,published,files}'"
                " FROM diffimages d JOIN jobs j ON j.id = d.job LEFT JOIN exposure_ids x"
                " ON x.dataset = d.dataset AND x.expid = d.expid"
                " WHERE d.job = %s", (job,))
    url, stars, expid, name, published = cur.fetchone()
    published = None if published is None else frozenset(published)
    base = url.rsplit("/", 1)[0] + "/"
    diff = image(url)
    sci = image(base + neighbour(SCIENCE, url, published))
    ref = image(base + neighbour(REFERENCE, url, published))
    kept = []
    if not stars:
        cur.execute("SELECT s.xfit, s.yfit, s.fluxfit / s.fluxerr FROM sources s"
                    " WHERE s.job = %s AND s.fluxerr > 0", (job,))
        kept = cur.fetchall()
    stars, chosen = cutout_stars(stars, kept, diff.shape)
    finite = diff[np.isfinite(diff)]
    sigma = 1.4826 * float(np.median(np.abs(finite - np.median(finite))))
    fig, axes = plt.subplots(1 + len(stars), 3, figsize=(9, 3 * (1 + len(stars))), squeeze=False)
    axes[0][0].imshow(thumbnail(diff), origin="lower", cmap="gray", vmin=-5 * sigma, vmax=5 * sigma)
    axes[0][0].set_title(f"job {job} expid {expid} ({name}): difference, {THUMB_BLOCK}x peak, ±5σ\n"
                         f" circled: {chosen}", fontsize=8)
    for s in stars:
        axes[0][0].plot(s["x"] / THUMB_BLOCK, s["y"] / THUMB_BLOCK, "o", mfc="none", mec="r", ms=6)
    axes[0][1].axis("off")
    axes[0][2].axis("off")
    for row, s in zip(axes[1:], stars):
        ix, iy, h = int(round(s["x"])), int(round(s["y"])), CUTOUT_HALF
        flux = star_flux(ref[iy - h:iy + h + 1, ix - h:ix + h + 1])
        for ax, (name, image) in zip(row, (("science", sci), ("reference", ref), ("difference", diff))):
            cut = image[iy - h:iy + h + 1, ix - h:ix + h + 1]
            title = f"{name} ({s['x']:.0f}, {s['y']:.0f})"
            if name == "difference" and flux > 0:
                ax.imshow(cut / flux, origin="lower", cmap="gray", vmin=-FLUX_STRETCH,
                          vmax=FLUX_STRETCH)
                title += f" / flux {flux:.3g}, ±{FLUX_STRETCH:g}"
            elif name == "difference":
                ax.imshow(cut, origin="lower", cmap="gray", vmin=-5 * sigma, vmax=5 * sigma)
            else:
                lo, hi = np.nanpercentile(cut, [1, 99.5])
                ax.imshow(cut, origin="lower", cmap="gray", vmin=lo, vmax=hi)
            ax.set_title(title, fontsize=8)
            ax.set_xticks([])
            ax.set_yticks([])
    path = out / f"run-{run}-difference-{job}.png"
    fig.tight_layout()
    fig.savefig(path, dpi=90)
    plt.close(fig)
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n", 1)[0])
    parser.add_argument("--run", type=int, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--no-gallery", action="store_true")
    args = parser.parse_args(argv)
    from rapidpipe.db.connection import connect

    args.out.mkdir(parents=True, exist_ok=True)
    with connect(application_name="inspect_run") as conn, conn.cursor() as cur:
        cur.execute(QUERY, (args.run,))
        names = [d[0] for d in cur.description]
        rows = [dict(zip(names, r)) for r in cur.fetchall()]
        text = [f"# Run {args.run}: job metrics", ""]
        for stage, table in tables(rows).items():
            text += [f"## {stage}", "", table, ""]
        report = args.out / f"run-{args.run}.md"
        report.write_text("\n".join(text))
        print(report)
        rendered = []
        if not args.no_gallery:
            for job in sample(rows):
                path = gallery(cur, args.run, job, args.out)
                rendered.append(path.name)
                print(path)
    print(f"Inspect run {args.run}: {len({r['job'] for r in rows})} jobs with metrics, "
          f"{len(tables(rows))} stages, gallery {json.dumps(rendered)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
