"""Attribute every raw difference detection of a run's images to a cause: the attribution count.

Outside the pipeline, like ``completeness.py``: it reads the database (one read-only REPEATABLE READ
transaction through ``rapidpipe.db.connection``), the files of the run's difference, packet and intake jobs
and the L2 inputs in S3, and writes nothing but its own files under ``--out``. Each file is read where its
job's manifest says it is: the job's own prefix or the expiring one beside it, and for an L2 input the URL
its intake read.

For each image with a published difference in ``--run`` (all of them, or those named in ``--images``,
one L2 stem per line), it reads the earliest catalogues of the difference (SExtractor on the
difference and on its negation, uncapped and unfiltered: ``<catalog-stem>.txt`` and
``<catalog-stem>_negative.txt`` in the difference job's ``diff/``) and gives every detection:

- its detector pixel, ``(XWIN_IMAGE - 1, YWIN_IMAGE - 1)``, 0-based column then row (checked by
  measurement: Gaia stars through the L2 gwcs land 0.06 to 0.15 px from their light; the
  difference is 4089 square with the extra row and column at the end, so the pixel indexes the L2
  4088 square array directly);
- whether it reached the difference job's ``xsources.parquet`` (joined on ``num`` and sign; the database
  holds only part of that file) and how many packets (alerts) came from it, by the index files of the
  image's packet sets, and whether its set passed the gate (``[gate]
  fatal_infobitssci_bit_mask`` of the run against the difference's ``infobitssci``);
- the labels: the OR of the L2 ``dq`` within the core (pixel centres within 1 and 3 px), the
  persistence candidate (seconds since an exposure of the same detector that ended at most an hour
  before this one started saturated a core pixel), the nearest Gaia star (proper motion carried to
  the exposure's epoch) and the nearest one brighter than G 17, the nearest known object, and the
  distance to the nearest source of the science and resampled-reference gain-match catalogues;
- three labels taken from outside the pipeline, each only when its input is given: the single-exposure
  hit (``--hits``: an event of the detection's own sign within 1.5 px of it in the same exposure, as
  found by rap's rule, a pixel beyond 5 err in exactly one exposure of the detector's stack with no
  recurrence at its sky position), the bright star's footprint (``--footprints``: the halo, spike and
  ghost maps of the stars predicted to saturate, each kept as its own label) and L2's ``chisq`` above
  10 in the core (the largest value over the core's pixels).

Each image also gets 20,000 positions drawn uniformly from the pixels where the published difference
is finite and nonzero, labelled the same way: the chance level of every class.

The primary cause is the first that holds
(:func:`primary`): an L2 flag in the core, then the single-exposure hit, then the persistence
candidate, then a Gaia star (G < 17 within 3", any within 1"), then a known object (within 1"), then
the bright star's footprint, else unexplained. Without ``--hits`` and ``--footprints`` those two
causes are empty. ``chisq`` above 10 is a label, never a cause.

Usage (the database login as ``rt sql`` takes it: ``RAPID_PARAMETER_PATH`` and the host's role)::

    python3 scripts/attribution_count.py --run N --images stems.txt \\
        --gaia gaia_sources.csv --known ned_typed.csv [--hits HITDIR] [--footprints MAPDIR] \\
        --out OUTDIR [--workers 12]

``--gaia`` is a Gaia DR3 extract (``ra``, ``dec``, ``phot_g_mean_mag``, ``pmra``, ``pmdec``,
``phot_variable_flag``) covering the images; ``--known`` a list of known objects (``ra``, ``dec``,
and where present NED's ``prefphytype``, of which SN, V* and QSO are kept). Writes
``detections.parquet`` (one row per raw detection), ``random.parquet`` (the uniform control),
``images.json`` (per image: counts, predecessors, mapping check, valid fraction) and ``table.md``
(the cause table by visit, at both core radii). ``--tables-only`` rebuilds ``table.md`` from the
Parquet files already in ``--out``.

``--hits`` is a directory of one Parquet file per detector, ``WFI<nn>.parquet``, with one row per
single-exposure event (``exposure`` the L2 stem, ``sign`` +1 for a hit and -1 for a dip, ``x`` and
``y`` its peak's 0-based column and row); ``--footprints`` a directory of one ``<stem>.npz`` per
image holding ``halo``, ``spike`` and ``ghost``, each a 4088 x 4088 boolean map indexed [row, column]
and packed by ``numpy.packbits``. Both are made outside this tool, by rap's rules, from RAPID's
intake files.
"""
from __future__ import annotations

import argparse
import csv
import gzip
import io
import json
import os
import re
import sys
import tempfile
from collections import Counter
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

N = 4088                      # L2 detector array side
ARCSEC_PER_PX = 0.11          # WFI plate scale, for the arcsecond radii
RADII = (1, 3)                # core radii, px
PERSIST_WINDOW_S = 3600.0
BRIGHT_G = 17.0
STAR_R = 1.0                  # any Gaia star within this many arcsec
BRIGHT_R = 3.0                # a G < 17 star within this many arcsec
KNOWN_R = 1.0
SOURCE_R_PX = 1.5             # on a science or reference catalogue source
N_RANDOM = 20000
KNOWN_TYPES = ("SN", "V*", "QSO")
HIT_R_PX = 1.5                # rap's matching radius from a detection to a single-exposure event
CHISQ_LIMIT = 10.0            # L2 chisq above this in the core
FOOTPRINT_KINDS = ("halo", "spike", "ghost")

# romancal dq bits used by the table
SATURATED, JUMP_DET, GW_AFFECTED_DATA, PERSISTENCE = 2, 4, 16, 32
DO_NOT_USE, OUTLIER = 1, 128
DQ_BITS = dict(DO_NOT_USE=1, SATURATED=2, JUMP_DET=4, DROPOUT=8, GW_AFFECTED_DATA=16, PERSISTENCE=32, AD_FLOOR=64,
               OUTLIER=128, UNRELIABLE_ERROR=256, NON_SCIENCE=512, DEAD=1024, HOT=2048, WARM=4096, LOW_QE=8192,
               TELEGRAPH=32768, NONLINEAR=65536, BAD_REF_PIXEL=131072, NO_FLAT_FIELD=262144, NO_GAIN_VALUE=524288,
               NO_LIN_CORR=1048576, NO_SAT_CHECK=2097152, UNRELIABLE_BIAS=4194304, UNRELIABLE_DARK=8388608,
               UNRELIABLE_SLOPE=16777216, UNRELIABLE_FLAT=33554432, UNRELIABLE_RESET=268435456,
               OTHER_BAD_PIXEL=1073741824, REFERENCE_PIXEL=2147483648)
# detector flags: every bit but the event-like ones
STATIC = sum(v for k, v in DQ_BITS.items()
             if k not in ("DO_NOT_USE", "SATURATED", "JUMP_DET", "GW_AFFECTED_DATA", "PERSISTENCE", "OUTLIER"))

CAUSES = ("l2", "hit", "persist", "star", "known", "footprint", "unexplained")
CAUSE_NAMES = {"l2": "1. L2 flag in core", "hit": "2. single-exposure hit", "persist": "3. persistence candidate",
               "star": "4. Gaia star", "known": "5. known variable or transient",
               "footprint": "6. bright star's footprint", "unexplained": "7. unexplained"}

# the SExtractor columns read from a raw catalogue: (name, element of a vector column)
CAT_COLUMNS = {"num": ("NUMBER", 0), "sexflags": ("FLAGS", 0), "xwin": ("XWIN_IMAGE", 0), "ywin": ("YWIN_IMAGE", 0),
               "ra": ("ALPHAWIN_J2000", 0), "dec": ("DELTAWIN_J2000", 0), "flux3": ("FLUX_APER", 1),
               "fluxerr3": ("FLUXERR_APER", 1), "mag3": ("MAG_APER", 1), "iso0": ("ISO0", 0),
               "elong": ("ELONGATION", 0), "fwhm": ("FWHM_IMAGE", 0), "cls": ("CLASS_STAR", 0)}


# ---------------------------------------------------------------- labels and precedence (pure)

def labels(d: dict, r: int) -> dict:
    """The labels at core radius ``r`` from a detection table's columns (arrays).

    ``dq<r>`` the OR of L2 dq in the core; ``ps<r>`` seconds since a predecessor saturated a core pixel
    (NaN when none did); ``gaia_sep``, ``bright_sep``, ``known_sep`` arcsec to the nearest Gaia star,
    G < 17 Gaia star and known object (NaN when none). Where present, ``hit`` (a single-exposure event
    of the detection's sign within :data:`HIT_R_PX`), ``halo``, ``spike`` and ``ghost`` (the footprint
    maps at the detection's pixel) and ``chi<r>`` (the largest L2 chisq in the core) add the labels
    ``hit``, ``footprint`` (any of the three kinds), each kind, and ``chisq`` (above
    :data:`CHISQ_LIMIT`); absent, they are False."""
    dq = np.asarray(d[f"dq{r}"], dtype=np.int64)
    gsep = np.asarray(d["gaia_sep"], float)
    bsep = np.asarray(d["bright_sep"], float)
    ksep = np.asarray(d["known_sep"], float)
    bright = bsep <= BRIGHT_R
    no = np.zeros(len(dq), bool)

    def flag(k):
        return np.asarray(d[k], bool) if k in d else no

    out = dict(l2=dq != 0, persist=np.isfinite(np.asarray(d[f"ps{r}"], float)),
               star=(gsep <= STAR_R) | bright, bright=bright, known=ksep <= KNOWN_R, hit=flag("hit"))
    for k in FOOTPRINT_KINDS:
        out[k] = flag(k)
    out["footprint"] = out["halo"] | out["spike"] | out["ghost"]
    with np.errstate(invalid="ignore"):
        out["chisq"] = np.asarray(d[f"chi{r}"], float) > CHISQ_LIMIT if f"chi{r}" in d else no
    return out


def primary(lab: dict) -> dict:
    """One primary cause per detection, the first that holds in this order:
    L2 flag in core > single-exposure hit > persistence candidate > Gaia star > known object >
    bright star's footprint > unexplained."""
    out, taken = {}, np.zeros(len(lab["l2"]), bool)
    for c in CAUSES[:-1]:
        out[c] = lab[c] & ~taken
        taken |= lab[c]
    out["unexplained"] = ~taken
    return out


def l2_kinds(dq) -> dict:
    """The exclusive split of the L2 row: SATURATED, then JUMP_DET, then the static detector
    flags, then GW_AFFECTED_DATA as the only kind, then PERSISTENCE."""
    dq = np.asarray(dq, dtype=np.int64)
    sat = (dq & SATURATED) != 0
    jump = ((dq & JUMP_DET) != 0) & ~sat
    static = ((dq & STATIC) != 0) & ((dq & (SATURATED | JUMP_DET)) == 0)
    gw = ((dq & GW_AFFECTED_DATA) != 0) & ((dq & (STATIC | SATURATED | JUMP_DET)) == 0)
    return {"SATURATED": sat, "JUMP_DET (not saturated)": jump, "other detector flags (no SAT, no JUMP)": static,
            "GW_AFFECTED_DATA only": gw, "PERSISTENCE flag": (dq & PERSISTENCE) != 0}


def core_values(dq, since, x, y, radii=RADII, chisq=None) -> dict:
    """For positions (x, y) (0-based column, row): the OR of ``dq``, the minimum of ``since`` and, when
    given, the largest finite ``chisq`` over the pixels whose centres lie within each radius. Pixels off
    the array contribute nothing."""
    x = np.asarray(x, float)
    y = np.asarray(y, float)
    h = int(np.ceil(max(radii)))
    off = np.mgrid[-h:h + 1, -h:h + 1].reshape(2, -1).T      # (dy, dx)
    ny, nx = dq.shape
    ix, iy = np.rint(x).astype(int), np.rint(y).astype(int)
    px = ix[:, None] + off[None, :, 1]
    py = iy[:, None] + off[None, :, 0]
    d2 = (px - x[:, None]) ** 2 + (py - y[:, None]) ** 2
    inside = (px >= 0) & (px < nx) & (py >= 0) & (py < ny)
    pxc, pyc = np.clip(px, 0, nx - 1), np.clip(py, 0, ny - 1)
    dqv = np.where(inside, dq[pyc, pxc], 0)
    sv = np.where(inside, since[pyc, pxc], np.inf)
    if chisq is not None:
        cv = np.where(inside, chisq[pyc, pxc], np.nan)
        cv = np.where(np.isfinite(cv), cv, -np.inf)
    out = {}
    for r in radii:
        c = d2 <= r * r
        out[f"dq{r}"] = np.bitwise_or.reduce(np.where(c, dqv, 0), axis=1)
        s = np.min(np.where(c, sv, np.inf), axis=1)
        out[f"ps{r}"] = np.where(np.isinf(s), np.nan, s)
        if chisq is not None:
            m = np.max(np.where(c, cv, -np.inf), axis=1)
            out[f"chi{r}"] = np.where(np.isinf(m), np.nan, m).astype(np.float32)
    return out


def hit_labels(events, x, y, sign) -> dict:
    """Whether a single-exposure event of the given sign lies within :data:`HIT_R_PX` of each position, and
    the distance in pixels to the nearest one (NaN beyond). ``events`` holds ``sign``, ``x``, ``y`` arrays
    of one exposure; ``sign`` is +1 or -1 per position."""
    from scipy.spatial import cKDTree
    x, y, sign = np.asarray(x, float), np.asarray(y, float), np.asarray(sign)
    sep = np.full(len(x), np.nan)
    es, ex, ey = (np.asarray(events[k]) for k in ("sign", "x", "y"))
    for sg in (1, -1):
        m, e = sign == sg, es == sg
        if m.any() and e.any():
            dist, _ = cKDTree(np.c_[ex[e], ey[e]].astype(float)).query(np.c_[x[m], y[m]],
                                                                       distance_upper_bound=HIT_R_PX)
            sep[m] = np.where(np.isfinite(dist), dist, np.nan)
    return dict(hit=np.isfinite(sep), hit_sep_px=sep)


def footprint_labels(maps: dict, x, y) -> dict:
    """Each footprint kind's map at the pixel holding each position (False off the array)."""
    xi = np.floor(np.asarray(x, float) + 0.5).astype(int)
    yi = np.floor(np.asarray(y, float) + 0.5).astype(int)
    ny, nx = maps[FOOTPRINT_KINDS[0]].shape
    on = (xi >= 0) & (xi < nx) & (yi >= 0) & (yi < ny)
    out = {}
    for k in FOOTPRINT_KINDS:
        v = np.zeros(len(xi), bool)
        v[on] = maps[k][yi[on], xi[on]]
        out[k] = v
    return out


# ---------------------------------------------------------------- inputs

def read_sextractor(text: str) -> dict:
    """The :data:`CAT_COLUMNS` of a SExtractor ASCII_HEAD catalogue, by name."""
    pos = {}
    for line in text.splitlines():
        if not line.startswith("#"):
            break
        f = line.split()
        pos[f[2]] = int(f[1]) - 1
    want = {k: pos[name] + el for k, (name, el) in CAT_COLUMNS.items()}
    a = np.loadtxt(io.StringIO(text), comments="#", usecols=list(want.values()), ndmin=2)
    return {k: a[:, i] for i, k in enumerate(want)}


def read_gaia(path: str):
    """(ra, dec, G, pmra, pmdec, variable) arrays from a Gaia DR3 CSV; rows without a position are dropped."""
    rows = []
    with open(path) as f:
        for r in csv.DictReader(f):
            try:
                ra, de = float(r["ra"]), float(r["dec"])
            except ValueError:
                continue
            g = float(r["phot_g_mean_mag"]) if r.get("phot_g_mean_mag") else np.nan
            rows.append((ra, de, g, float(r["pmra"] or 0.0), float(r["pmdec"] or 0.0),
                         float(r.get("phot_variable_flag") == "VARIABLE")))
    return np.array(rows, float).reshape(-1, 6)


def read_known(path: str | None):
    if not path:
        return np.zeros((0, 2))
    rows = []
    with open(path) as f:
        for r in csv.DictReader(f):
            if "prefphytype" in r and r["prefphytype"] not in KNOWN_TYPES:
                continue
            rows.append((float(r["ra"]), float(r["dec"])))
    return np.array(rows, float).reshape(-1, 2)


def carry(gaia, year: float):
    """Gaia positions carried from 2016.0 to ``year`` by proper motion (mas/yr)."""
    dt = year - 2016.0
    ra = gaia[:, 0] + gaia[:, 3] * dt / 3.6e6 / np.cos(np.radians(gaia[:, 1]))
    return ra, gaia[:, 1] + gaia[:, 4] * dt / 3.6e6


def s3_split(url: str):
    b, _, k = url[5:].partition("/")
    return b, k


def s3_get(s3, url: str, rng: str | None = None) -> bytes:
    b, k = s3_split(url)
    kw = {"Range": rng} if rng else {}
    return s3.get_object(Bucket=b, Key=k, **kw)["Body"].read()


def fetch_asdf(s3, url: str, arrays, workdir: str):
    """The named arrays and the gwcs of an L2 asdf in S3, read sparsely: the tree, the block index, every
    block's header and only the named arrays' blocks."""
    import asdf
    b, k = s3_split(url)
    size = s3.head_object(Bucket=b, Key=k)["ContentLength"]

    def rng(a, z):
        return s3_get(s3, url, f"bytes={a}-{z}")

    tail = rng(max(0, size - 65536), size - 1)
    i = tail.find(b"#ASDF BLOCK INDEX")
    idx = [int(v) for v in re.findall(rb"^- (\d+)", tail[i:], re.M)]
    head = rng(0, idx[0] - 1)
    txt = head.decode("latin1")
    src = {}
    for a in arrays:
        m = re.search(r"\n\s+" + a + r": !core/ndarray-[\d.]+\n(?:\s+\w+:.*\n){0,6}?\s+source: (\d+)", txt)
        src[a] = int(m.group(1))
    fd, path = tempfile.mkstemp(suffix=".asdf", dir=workdir)
    try:
        with os.fdopen(fd, "r+b") as f:
            f.truncate(size)
            f.seek(0)
            f.write(head)
            f.seek(size - len(tail))
            f.write(tail)
            for o in idx:
                f.seek(o)
                f.write(rng(o, o + 63))
            for a, n in src.items():
                a0 = idx[n]
                a1 = idx[n + 1] - 1 if n + 1 < len(idx) else size - len(tail) + i - 1
                f.seek(a0)
                f.write(rng(a0, a1))
        with asdf.open(path, lazy_load=True, memmap=False) as af:
            r = af.tree["roman"]
            out = {a: np.array(r[a]) for a in arrays}
            out["wcs"] = r["meta"]["wcs"]
        return out
    finally:
        os.remove(path)


def decimal_year(t: datetime) -> float:
    y0 = datetime(t.year, 1, 1)
    return t.year + (t - y0).total_seconds() / (datetime(t.year + 1, 1, 1) - y0).total_seconds()


def l2_stem(filename: str) -> str:
    return filename.rsplit("/", 1)[-1].split("_cal.")[0]


# ---------------------------------------------------------------- the database

IMAGES_SQL = """
select d.expid, d.sca, d.job, d.infobitssci, d.filename, l.filename as l2, l.dateobs, l.exptime, l.dataset,
       i.manifest ->> 'source' as source,
       jsonb_build_object('prefix', j.manifest -> 'prefix', 'expiring_prefix', j.manifest -> 'expiring_prefix',
                          'files', j.manifest -> 'files', 'outputs', j.manifest -> 'outputs') as manifest
from diffimages d join jobs j on j.id = d.job join l2files l on l.expid = d.expid and l.sca = d.sca
     and l.dataset = d.dataset join jobs i on i.id = l.job
where j.run = %s and j.state = 'published' and d.status = 1
"""
NEAR_SQL = """
select l.expid, l.sca, l.filename, l.dateobs, l.exptime, i.manifest ->> 'source' from l2files l
join jobs i on i.id = l.job
where l.dataset = %s and l.sca = any(%s) and l.dateobs between %s and %s
"""
SETS_SQL = """
select p.source_job, p.index_filename from packets p join jobs j on j.id = p.job
where j.run = %s and p.source_job = any(%s) and p.npackets > 0
"""


def read_database(run: int, stems: set | None):
    """Everything the count needs from the database, in one read-only snapshot."""
    from datetime import timedelta
    from rapidpipe.db.connection import connect
    with connect(application_name="attribution_count") as conn:
        conn.set_session(isolation_level="REPEATABLE READ", readonly=True)
        with conn.cursor() as cur:
            cur.execute("select settings, dataset from runs where id = %s", (run,))
            settings, dataset = cur.fetchone()
            settings = settings if isinstance(settings, dict) else json.loads(settings)
            cur.execute(IMAGES_SQL, (run,))
            cols = [c[0] for c in cur.description]
            images = [dict(zip(cols, r)) for r in cur.fetchall()]
            for im in images:
                im["stem"] = l2_stem(im["l2"])
            if stems is not None:
                missing = stems - {im["stem"] for im in images}
                if missing:
                    raise SystemExit(f"{len(missing)} named images have no published difference in run {run}: "
                                     + ", ".join(sorted(missing)[:5]))
                images = [im for im in images if im["stem"] in stems]
            t0 = min(im["dateobs"] for im in images) - timedelta(seconds=PERSIST_WINDOW_S + 3600)
            t1 = max(im["dateobs"] for im in images)
            cur.execute(NEAR_SQL, (dataset, sorted({im["sca"] for im in images}), t0, t1))
            near = [dict(expid=r[0], sca=r[1], stem=l2_stem(r[2]), dateobs=r[3], exptime=float(r[4]), source=r[5])
                    for r in cur.fetchall()]
            jobs = sorted({im["job"] for im in images})
            cur.execute(SETS_SQL, (run, jobs))
            indexes = {}
            for job, url in cur.fetchall():
                indexes.setdefault(job, []).append(url)
            for im in images:
                im["indexes"] = indexes.get(im["job"], [])
    return dict(run=run, dataset=dataset, settings=settings, images=images, near=near)


# ---------------------------------------------------------------- a job's files

def file_url(manifest: dict, path: str) -> str:
    """Where the job of ``manifest`` put its file ``path``: its own prefix, or the expiring one beside it when the
    manifest's ``files`` say so."""
    from rapidpipe.products import stores
    aside = any(f["path"] == path and f["store"] == stores.EXPIRING for f in manifest.get("files") or [])
    return manifest["expiring_prefix" if aside else "prefix"].rstrip("/") + "/" + path


def read_xsids(manifest: dict, client=None) -> dict:
    """``(num, sign) -> xsid`` of every row of a difference job's ``xsources`` output; sign 1 positive, 0 negative."""
    from rapidpipe.foundation.published import read_file
    (path,) = [o["path"] for o in manifest["outputs"] if o["table"] == "xsources"]
    t = read_file(file_url(manifest, path), ("num", "isdiffpos", "xsid"), client).to_pydict()
    return {(n, int(p)): x for n, p, x in zip(t["num"], t["isdiffpos"], t["xsid"])}


def read_alert_counts(indexes: list[str], job: int, client=None) -> dict:
    """``sid -> alerts`` of the difference ``job``'s sources, over the packet sets' index files ``indexes``."""
    from rapidpipe.foundation.published import read_file
    counts = Counter()
    for url in indexes:
        t = read_file(url, ("source_job", "sid"), client).to_pydict()
        counts.update(s for j, s in zip(t["source_job"], t["sid"]) if j == job)
    return counts


# ---------------------------------------------------------------- one image

def sat_pixels(s3, exposure: dict, cache: str, workdir: str):
    """The flat indices of the saturated pixels of ``exposure``'s L2 file, the one its intake read (``source``)."""
    c = os.path.join(cache, f"{exposure['stem']}.npy")
    if os.path.exists(c):
        return np.load(c)
    z = fetch_asdf(s3, exposure["source"], ["dq"], workdir)
    idx = np.flatnonzero(z["dq"] & SATURATED).astype(np.uint32)
    tmp = c + f".{os.getpid()}.npy"
    np.save(tmp, idx)
    os.replace(tmp, c)
    return idx


def nearest(tree, xy, n_pts):
    if n_pts == 0:
        return np.full(len(xy), np.nan), np.zeros(len(xy), int)
    d, j = tree.query(xy)
    return d, np.minimum(j, n_pts - 1)


def attribute_image(im: dict, ctx: dict):
    """The labelled detections and random positions of one image, and its summary."""
    import boto3
    import pandas as pd
    from astropy.io import fits
    from scipy.spatial import cKDTree

    s3 = boto3.client("s3", region_name=os.environ.get("AWS_DEFAULT_REGION", "us-east-1"))
    work = ctx["workdir"]
    z = fetch_asdf(s3, im["source"], ["dq", "chisq"], work)
    dq, chisq, wcs = z["dq"], z["chisq"], z["wcs"]
    events = maps = None
    if ctx.get("hits"):
        import pyarrow.parquet as pq
        events = pq.read_table(os.path.join(ctx["hits"], f"WFI{im['sca']:02d}.parquet"), columns=["sign", "x", "y"],
                               filters=[("exposure", "=", im["stem"])]).to_pydict()
    if ctx.get("footprints"):
        with np.load(os.path.join(ctx["footprints"], f"{im['stem']}.npz")) as fz:
            maps = {k: np.unpackbits(fz[k], count=N * N).reshape(N, N).astype(bool) for k in FOOTPRINT_KINDS}
    t0 = im["dateobs"].timestamp()
    since = np.full(N * N, np.inf, dtype=np.float32)
    preds = []
    for p in sorted(ctx["near"].get(im["sca"], []), key=lambda p: p["dateobs"]):
        p0 = p["dateobs"].timestamp()
        p1 = p0 + p["exptime"]
        if p0 < t0 and p1 <= t0 and t0 - p1 <= PERSIST_WINDOW_S:
            idx = sat_pixels(s3, p, ctx["satcache"], work)
            since[idx] = np.minimum(since[idx], t0 - p1)
            preds.append((p["stem"], round(t0 - p1, 1), int(idx.size)))
    since = since.reshape(N, N)

    gaia = ctx["gaia"]
    gra, gde = carry(gaia, decimal_year(im["dateobs"]))
    gx, gy = wcs.world_to_pixel_values(gra, gde)
    on = np.isfinite(gx) & (gx > -20) & (gx < N + 20) & (gy > -20) & (gy < N + 20)
    gi = np.flatnonzero(on)
    gb = gi[gaia[gi, 2] < BRIGHT_G]
    tree_g = cKDTree(np.c_[gx[gi], gy[gi]]) if len(gi) else None
    tree_b = cKDTree(np.c_[gx[gb], gy[gb]]) if len(gb) else None
    known = ctx["known"]
    if len(known):
        kx, ky = wcs.world_to_pixel_values(known[:, 0], known[:, 1])
        kf = np.flatnonzero(np.isfinite(kx) & np.isfinite(ky))
    else:
        kf = []
    tree_k = cKDTree(np.c_[kx[kf], ky[kf]]) if len(kf) else None

    manifest = im["manifest"]
    diff = im["filename"].removeprefix(manifest["prefix"].rstrip("/") + "/").rsplit("/", 1)[0]
    xs, pk = read_xsids(manifest, s3), read_alert_counts(im["indexes"], im["job"], s3)
    trees = {}
    info = dict(expid=im["expid"], sca=im["sca"], stem=im["stem"], visit=im["stem"].split("_")[0],
                start=im["dateobs"].isoformat(), job=im["job"], infobitssci=im["infobitssci"],
                passes=(im["infobitssci"] & ctx["gate_mask"]) == 0, predecessors=preds)
    for tag, fn in ctx["source_catalogs"].items():
        text = s3_get(s3, file_url(manifest, f"{diff}/{fn}")).decode()
        b = np.loadtxt(io.StringIO(text), comments="#", usecols=(2, 3), ndmin=2)
        trees[tag] = cKDTree(b - 1)
        info[f"n_{tag}_sources"] = len(b)

    def label_positions(x, y, sign=None):
        """Labels at (x, y); ``sign`` +1 or -1 per position, or None for the control, which gets the hit
        label for both signs (``hit_pos``, ``hit_neg``)."""
        xy = np.c_[x, y]
        out = core_values(dq, since, x, y, chisq=chisq)
        if events is not None:
            if sign is None:
                for tag, sg in (("pos", 1), ("neg", -1)):
                    out[f"hit_{tag}"] = hit_labels(events, x, y, np.full(len(x), sg))["hit"]
            else:
                out.update(hit_labels(events, x, y, sign))
        if maps is not None:
            out.update(footprint_labels(maps, x, y))
        dg, jg = nearest(tree_g, xy, len(gi))
        db, _ = nearest(tree_b, xy, len(gb))
        dk, _ = nearest(tree_k, xy, len(kf))
        out.update(gaia_sep=dg * ARCSEC_PER_PX, bright_sep=db * ARCSEC_PER_PX, known_sep=dk * ARCSEC_PER_PX)
        out["gaia_g"] = gaia[gi[jg], 2] if len(gi) else np.full(len(x), np.nan)
        out["gaia_var"] = gaia[gi[jg], 5].astype(np.int8) if len(gi) else np.zeros(len(x), np.int8)
        for tag, tr in trees.items():
            out[f"{tag}_sep_px"] = tr.query(xy)[0]
        return out

    frames = []
    for sign, suffix in ((1, ""), (0, "_negative")):
        cat = read_sextractor(s3_get(s3, file_url(manifest, f"{diff}/{ctx['catalog_stem']}{suffix}.txt")).decode())
        n = len(cat["num"])
        info[f"n_raw_{sign}"] = n
        x0, y0 = cat["xwin"] - 1, cat["ywin"] - 1
        sx, sy = wcs.world_to_pixel_values(cat["ra"], cat["dec"])
        info[f"sky_pix_p95_{sign}"] = float(np.nanpercentile(np.hypot(sx - x0, sy - y0), 95)) if n else None
        lab = label_positions(x0, y0, np.full(n, 1 if sign else -1))
        num = cat["num"].astype(int)
        xsid = np.array([xs.get((k, sign), -1) for k in num])
        npk = np.array([pk.get(s, 0) if s >= 0 else 0 for s in xsid])
        with np.errstate(divide="ignore", invalid="ignore"):
            snr = np.where(cat["fluxerr3"] > 0, cat["flux3"] / cat["fluxerr3"], np.nan)
        frames.append(pd.DataFrame(dict(
            expid=im["expid"], sca=im["sca"], visit=info["visit"], pos=np.int8(sign), num=num,
            sexflags=cat["sexflags"].astype(int), x=x0, y=y0, ra=cat["ra"], dec=cat["dec"],
            flux3=cat["flux3"], snr3=snr, mag3=cat["mag3"], iso0=cat["iso0"].astype(int), elong=cat["elong"],
            fwhm=cat["fwhm"], cls=cat["cls"], in_xs=xsid >= 0, xsid=xsid, n_packets=npk,
            set_passes=bool(info["passes"]), **lab)))
    det = pd.concat(frames, ignore_index=True)
    if events is not None:
        info["n_hits"] = int((np.asarray(events["sign"]) == 1).sum())
        info["n_dips"] = int((np.asarray(events["sign"]) == -1).sum())
    if maps is not None:
        info.update({f"{k}_fraction": float(maps[k].mean()) for k in FOOTPRINT_KINDS})
    info["n_xsources"] = int(det["in_xs"].sum())
    info["n_alerts"] = int(det["n_packets"].sum())

    raw = s3_get(s3, im["filename"])
    if raw[:2] == b"\x1f\x8b":
        raw = gzip.decompress(raw)
    with fits.open(io.BytesIO(raw)) as hd:
        d = hd[0].data
        valid = (np.isfinite(d) & (d != 0))[:N, :N]   # the padded last row and column are off the detector
    del raw
    info["valid_fraction"] = float(valid.mean())
    rng = np.random.default_rng(im["expid"] * 100 + im["sca"])
    vi = np.flatnonzero(valid.ravel())
    pick = rng.choice(vi, size=N_RANDOM, replace=False)
    ry = (pick // N).astype(float) + rng.uniform(-0.5, 0.5, N_RANDOM)
    rx = (pick % N).astype(float) + rng.uniform(-0.5, 0.5, N_RANDOM)
    rnd = pd.DataFrame(dict(expid=im["expid"], sca=im["sca"], visit=info["visit"], x=rx, y=ry,
                            **label_positions(rx, ry)))
    return det, rnd, info


def _worker(args):
    im, ctx = args
    det, rnd, info = attribute_image(im, ctx)
    print(f"{im['stem']} raw {info['n_raw_1']} {info['n_raw_0']} preds {len(info['predecessors'])}",
          file=sys.stderr, flush=True)
    return det, rnd, info


# ---------------------------------------------------------------- tables

ALERT_NOTE = ("Alerts are censored by the packet cap of 2,000 a set, so a share of alerts is a share of the "
              "alerts the cap let through, not of what would have been sent.")


def _arrays(det):
    return dict(n=len(det), inxs=det["in_xs"].to_numpy(), alert=det["n_packets"].to_numpy() > 0,
                passed=det["set_passes"].to_numpy(), vis=det["visit"].to_numpy(), g=det["gaia_g"].to_numpy(),
                pos=det["pos"].to_numpy() == 1)


def _visits(det):
    return list(dict.fromkeys(det.sort_values("expid")["visit"]))


def cause_table(det, r: int) -> str:
    """The cause table at core radius ``r``: rows of primary causes and their splits, then the labels
    whatever their precedence; columns by visit, with shares of raw detections and of alerts."""
    visits = _visits(det)
    a = _arrays(det)
    lab = labels(det, r)
    p = primary(lab)
    n_alert = int(a["alert"].sum())

    def row(name, m):
        c = [int((m & (a["vis"] == v)).sum()) for v in visits]
        t, al = int(m.sum()), int((m & a["alert"]).sum())
        return (f"| {name} | " + " | ".join(f"{v:,}" for v in c) + f" | {t:,} | {100 * t / max(a['n'], 1):.1f} % | "
                f"{int((m & a['inxs']).sum()):,} | {al:,} | {100 * al / max(n_alert, 1):.1f} % | "
                f"{int((m & a['alert'] & a['passed']).sum()):,} |")

    out = [f"| cause | {' | '.join(visits)} | total | share of raw | in xsources | alerts | share of alerts "
           "| alerts in passed sets |",
           "|" + "---|" * (len(visits) + 7),
           row("all raw detections", np.ones(a["n"], bool)), row("positive", a["pos"]), row("negative", ~a["pos"])]
    for c in CAUSES:
        out.append(row(CAUSE_NAMES[c], p[c]))
        if c == "l2":
            for k, m in l2_kinds(det[f"dq{r}"]).items():
                out.append(row(f"  of which {k}", p["l2"] & m))
        if c == "star":
            out.append(row('  of which bright (G < 17 within 3")', p["star"] & lab["bright"]))
            out.append(row('  of which other (any within 1")', p["star"] & ~lab["bright"] & (a["g"] >= BRIGHT_G)))
        if c == "footprint":
            for k in FOOTPRINT_KINDS:
                out.append(row(f"  carrying {k} (not exclusive)", p["footprint"] & lab[k]))
    out.append(row("label: single-exposure hit, any precedence", lab["hit"]))
    out.append(row("label: L2 chisq > 10 in core", lab["chisq"]))
    out.append(row("label: bright star's footprint, any precedence", lab["footprint"]))
    for k in FOOTPRINT_KINDS:
        out.append(row(f"  label: {k}", lab[k]))
    out.append(row("hit and chisq > 10", lab["hit"] & lab["chisq"]))
    out.append(row("hit, not chisq > 10", lab["hit"] & ~lab["chisq"]))
    out.append(row("chisq > 10, not hit", ~lab["hit"] & lab["chisq"]))
    out.append(row("neither hit nor chisq > 10", ~lab["hit"] & ~lab["chisq"]))
    return "\n".join(out)


def _control_labels(rnd, r: int, sign: int) -> dict:
    """The control's labels read as if every position were a detection of ``sign``."""
    d = {k: rnd[k].to_numpy() for k in rnd.columns}
    key = "hit_pos" if sign == 1 else "hit_neg"
    if key in d:
        d["hit"] = d[key]
    lab = labels(d, r)
    lab.update({f"primary {c}": v for c, v in primary(lab).items()})
    return lab


CHANCE_ROWS = ([f"primary {c}" for c in CAUSES] + ["hit", "chisq", "footprint"] + list(FOOTPRINT_KINDS)
               + ["l2", "star", "bright", "persist"])
CHANCE_NAMES = dict({f"primary {c}": CAUSE_NAMES[c] for c in CAUSES}, hit="label: single-exposure hit",
                    chisq="label: L2 chisq > 10 in core", footprint="label: bright star's footprint",
                    halo="label: halo", spike="label: spike", ghost="label: ghost", l2="label: L2 flag in core",
                    star="label: Gaia star", bright='label: G < 17 within 3"', persist="label: persistence candidate")


def chance_table(det, rnd, r: int) -> str:
    """Each class observed against the uniform control, image by image and sign by sign: the share of raw
    detections (by visit and in all) and of alerts, each beside the share expected by chance."""
    visits = _visits(det)
    a = _arrays(det)
    lab = labels(det, r)
    lab.update({f"primary {c}": v for c, v in primary(lab).items()})
    key_o = det["expid"].to_numpy() * 100 + det["sca"].to_numpy()
    key_r = rnd["expid"].to_numpy() * 100 + rnd["sca"].to_numpy()
    imgs, inv_r = np.unique(key_r, return_inverse=True)
    n_r = np.bincount(inv_r, minlength=len(imgs))
    inv_o = np.searchsorted(imgs, key_o)
    ctl = {s: _control_labels(rnd, r, s) for s in (1, -1)}
    sgn = np.where(a["pos"], 1, -1)

    def expected(cls, m):
        """Expected count of ``cls`` among the detections ``m``: each detection weighted by the share of its
        own image's control positions in the class, read with its sign."""
        e = 0.0
        for s in (1, -1):
            frac = np.bincount(inv_r, weights=ctl[s][cls], minlength=len(imgs)) / n_r
            sel = m & (sgn == s)
            e += float(frac[inv_o[sel]].sum())
        return e

    head = ("| class | " + " | ".join(f"{v}: share of raw (chance)" for v in visits)
            + " | all: observed | share of raw (chance) | ratio | alerts | share of alerts (chance) |")
    out = [head, "|" + "---|" * (len(visits) + 6)]
    n_alert = max(int(a["alert"].sum()), 1)
    for cls in CHANCE_ROWS:
        v = np.asarray(lab[cls], bool)
        cells = []
        for vi in visits:
            mv = a["vis"] == vi
            nv = max(int(mv.sum()), 1)
            cells.append(f"{100 * (v & mv).sum() / nv:.1f} % ({100 * expected(cls, mv) / nv:.1f} %)")
        o, e = int(v.sum()), expected(cls, np.ones(a["n"], bool))
        oa, ea = int((v & a["alert"]).sum()), expected(cls, a["alert"])
        ratio = f"{o / e:.2f}" if e else "n/a"
        out.append(f"| {CHANCE_NAMES[cls]} | " + " | ".join(cells)
                   + f" | {o:,} | {100 * o / max(a['n'], 1):.1f} % ({100 * e / max(a['n'], 1):.1f} %) | {ratio} | "
                   f"{oa:,} | {100 * oa / n_alert:.1f} % ({100 * ea / n_alert:.1f} %) |")
    return "\n".join(out)


FIRST_CAUSES = ("l2", "persist", "star", "known", "unexplained")


def first_primary(lab: dict) -> dict:
    """The primary cause with the hit and the footprint left out, for the cross table."""
    return primary(dict(lab, hit=np.zeros_like(lab["l2"]), footprint=np.zeros_like(lab["l2"])))


def cross_table(det, r: int) -> str:
    """The primary cause without hit or footprint against those labels: how much of each row the hit, the
    footprint and chisq > 10 account for, of raw detections and of alerts."""
    a = _arrays(det)
    lab = labels(det, r)
    old = first_primary(lab)
    kinds = l2_kinds(det[f"dq{r}"])
    rows = [(CAUSE_NAMES[c].split(". ", 1)[1], old[c]) for c in FIRST_CAUSES]
    rows.insert(1, ("  of which JUMP_DET (not saturated)", old["l2"] & kinds["JUMP_DET (not saturated)"]))
    rows.insert(4, ('  of which bright (G < 17 within 3")', old["star"] & lab["bright"]))
    rows.insert(5, ('  of which other (any within 1")', old["star"] & ~lab["bright"] & (a["g"] >= BRIGHT_G)))
    rows.append(("all", np.ones(a["n"], bool)))
    cols = [("hit", lab["hit"]), ("footprint", lab["footprint"]), ("hit or footprint", lab["hit"] | lab["footprint"]),
            ("chisq > 10", lab["chisq"])]
    out = ["| primary cause without hit or footprint | raw | " + " | ".join(f"with {c}" for c, _ in cols)
           + " | alerts | " + " | ".join(f"alerts with {c}" for c, _ in cols) + " |",
           "|" + "---|" * (3 + 2 * len(cols))]
    for name, m in rows:
        n, na = int(m.sum()), int((m & a["alert"]).sum())
        cr = [f"{int((m & v).sum()):,} ({100 * (m & v).sum() / max(n, 1):.1f} %)" for _, v in cols]
        ca = [f"{int((m & v & a['alert']).sum()):,} ({100 * (m & v & a['alert']).sum() / max(na, 1):.1f} %)"
              for _, v in cols]
        out.append(f"| {name} | {n:,} | " + " | ".join(cr) + f" | {na:,} | " + " | ".join(ca) + " |")
    return "\n".join(out)


def write_tables(outdir: Path):
    import pandas as pd
    det = pd.read_parquet(outdir / "detections.parquet")
    rnd = pd.read_parquet(outdir / "random.parquet")
    parts = [f"Images: {det.groupby(['expid', 'sca']).ngroups}; raw detections: {len(det):,}\n", ALERT_NOTE, ""]
    for r in RADII:
        parts += [f"## Primary cause, core radius {r} px\n", cause_table(det, r), "",
                  f"Against chance (uniform control, read with each detection's sign), core radius {r} px. "
                  + ALERT_NOTE + "\n", chance_table(det, rnd, r), "",
                  f"The primary cause without hit or footprint against those labels and chisq, core radius {r} px. "
                  + ALERT_NOTE + "\n", cross_table(det, r), ""]
    (outdir / "table.md").write_text("\n".join(parts) + "\n")


# ---------------------------------------------------------------- main

def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--run", type=int, required=True)
    ap.add_argument("--images", help="file of L2 stems, one per line (default: every published difference)")
    ap.add_argument("--gaia", help="Gaia DR3 CSV covering the images")
    ap.add_argument("--known", help="known objects CSV (ra, dec[, prefphytype])")
    ap.add_argument("--out", required=True, type=Path)
    ap.add_argument("--catalog-stem", default="sfftdiffimage_masked",
                    help="the raw difference catalogues' name in diff/ (default: SFFT's)")
    ap.add_argument("--hits", help="directory of single-exposure events, WFI<nn>.parquet (adds the hit label)")
    ap.add_argument("--footprints", help="directory of footprint maps, <stem>.npz (adds the footprint labels)")
    ap.add_argument("--workers", type=int, default=8)
    ap.add_argument("--tables-only", action="store_true")
    a = ap.parse_args(argv)
    a.out.mkdir(parents=True, exist_ok=True)
    if a.tables_only:
        write_tables(a.out)
        return 0
    if not a.gaia:
        ap.error("--gaia is required")
    import pandas as pd
    stems = None
    if a.images:
        stems = {s.strip() for s in Path(a.images).read_text().split() if s.strip()}
    db = read_database(a.run, stems)
    near = {}
    for p in db["near"]:
        near.setdefault(p["sca"], []).append(p)
    work = a.out / "work"
    (work / "sat").mkdir(parents=True, exist_ok=True)
    ctx = dict(workdir=str(work), satcache=str(work / "sat"),
               gate_mask=int(db["settings"]["gate"]["fatal_infobitssci_bit_mask"]), near=near,
               gaia=read_gaia(a.gaia), hits=a.hits, footprints=a.footprints, known=read_known(a.known),
               catalog_stem=a.catalog_stem,
               source_catalogs={"sci": "bkg_subbed_science_image_scigainmatchsexcat.txt",
                                "ref": "awaicgen_output_mosaic_image_resampled_refgainmatchsexcat.txt"})
    images = sorted(db["images"], key=lambda im: (im["sca"], im["dateobs"]))
    print(f"run {a.run} ({db['dataset']}): {len(images)} images", file=sys.stderr, flush=True)
    dets, rnds, infos = [], [], []
    with ProcessPoolExecutor(a.workers) as ex:
        for det, rnd, info in ex.map(_worker, [(im, ctx) for im in images]):
            dets.append(det)
            rnds.append(rnd)
            infos.append(info)
    pd.concat(dets, ignore_index=True).to_parquet(a.out / "detections.parquet", index=False)
    pd.concat(rnds, ignore_index=True).to_parquet(a.out / "random.parquet", index=False)
    (a.out / "images.json").write_text(json.dumps(infos, indent=1, default=str))
    write_tables(a.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
