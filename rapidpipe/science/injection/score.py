"""The score: every opportunity of an injected run followed to its one outcome.

An opportunity is one row of the truth: a catalogue source on a frame that covers it, whether or not it is
there then. The score starts from those rows and never from what the run made, so a frame without a product is
a loss and is counted as one.

A difference image shows a source's change against its reference, not its light. The expected change is the
source's flux (``catalogue.flux``) at the image's time less its mean flux over the reference's frames whose
footprint covers its position. A reference records no weight for a frame, so the mean has equal weights and the
row says so (``reference_approximate``); the coadd's own differ where a frame's pixels were masked.

A positive change is looked for among the positive detections and a negative one among the negative. A
``steady`` source, or a change within the image's noise, is a control: nothing is expected of it, a detection
of either sign is counted, and it is never a miss.

An image the reference rule does not search (``rapidpipe.foundation.generations``) is ``not_searched`` on every
source: its opportunities are counted and are in no share, since no alert was to be made of them.

:func:`score` follows a whole run's opportunities and :func:`score_image` one image's, to the same outcomes;
:func:`report` is what a set of them says. This module reads and writes no database and no store:
``rapidpipe.vpo.run_rows`` gives it a run's rows, for ``scripts/completeness.py`` and the duty ``injected-score``.
No pipeline stage imports it.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import numpy as np
import pandas as pd

from rapidpipe.science.alerts.calibration import NJY_ZERO_POINT
from rapidpipe.science.injection.catalogue import KINDS, PLACEMENTS, flux, tangent

#: The outcomes, in the order an opportunity can be lost. ``not_searched``: the run's reference rule makes no search
#: of the image, which is no loss. ``filtered``: in SExtractor's catalog and cut before
#: the source set. ``not_trigger``: in the source set, and no alert was made of it. ``alerted_held``: its alert
#: was made and the quality gate holds the image's set. ``unknown``: the run does not record why.
OUTCOMES = ("not_searched", "no_difference", "masked", "not_detected", "filtered", "not_trigger", "alerted_held",
            "alerted", "unknown")
#: Alerts an image left to the twin by the cuts on the real-bogus score.
RATES = (10, 100)
#: The width of a bin of expected change, in magnitudes.
BIN = 0.5
#: What names an image in every table here.
IMAGE = ["exposure", "sca"]


def match(rows: pd.DataFrame, sources: pd.DataFrame, radius_arcsec: float) -> pd.DataFrame:
    """``rows`` with the nearest of ``sources`` on the same image (``expid``, ``sca``) within the radius:
    ``job``, ``sid`` and ``offset_arcsec``, null where there is none.

    With a column ``sign`` in ``rows``, 1 takes only sources with ``isdiffpos``, -1 only those without, 0 either.
    """
    out = rows.reset_index(drop=True)
    job, sid = (pd.array([pd.NA] * len(out), dtype="Int64") for _ in range(2))
    offset = np.full(len(out), np.nan)
    by_image = sources.groupby(["expid", "sca"]).indices
    for key, idx in out.groupby(["expid", "sca"]).indices.items():
        if key not in by_image:
            continue
        s, t = sources.iloc[by_image[key]], out.iloc[idx]
        d = _separations(t, s)
        if "sign" in t:
            sign, positive = t["sign"].to_numpy()[:, None], s["isdiffpos"].to_numpy(bool)[None, :]
            d[((sign > 0) & ~positive) | ((sign < 0) & positive)] = np.inf
        best = np.argmin(d, axis=1)
        dist = d[np.arange(len(t)), best]
        hit = dist <= radius_arcsec
        job[idx[hit]], sid[idx[hit]] = s["job"].to_numpy()[best[hit]], s["sid"].to_numpy()[best[hit]]
        offset[idx[hit]] = dist[hit]
    return out.assign(job=job, sid=sid, offset_arcsec=offset)


def _separations(a: pd.DataFrame, b: pd.DataFrame) -> np.ndarray:
    """Arcseconds between each position of ``a`` (rows) and of ``b`` (columns), for small separations."""
    ra, dec = (a[c].to_numpy(float)[:, None] for c in ("ra", "dec"))
    dx = ((b["ra"].to_numpy(float)[None, :] - ra + 180.0) % 360.0 - 180.0) * np.cos(np.radians(dec))
    return np.hypot(dx, b["dec"].to_numpy(float)[None, :] - dec) * 3600.0


def inside(frame: Any, ra: np.ndarray, dec: np.ndarray) -> np.ndarray:
    """Which positions the footprint of ``frame`` covers: its corners ``ra1``, ``dec1`` to ``ra4``, ``dec4``,
    in order around it, joined by great circles."""
    d, d1 = np.radians(dec), np.radians(frame["dec1"])
    # The projection holds one hemisphere; the other falls on it too.
    near = np.sin(d) * np.sin(d1) + np.cos(d) * np.cos(d1) * np.cos(np.radians(ra - frame["ra1"])) > 0
    corners = tangent([frame[f"ra{i}"] for i in range(1, 5)], [frame[f"dec{i}"] for i in range(1, 5)],
                      frame["ra1"], frame["dec1"])
    p = tangent(ra, dec, frame["ra1"], frame["dec1"])
    side = np.roll(corners, -1, axis=0) - corners
    turn = [s[0] * (p[:, 1] - c[1]) - s[1] * (p[:, 0] - c[0]) for s, c in zip(side, corners)]
    return near & (np.all(np.array(turn) >= 0, axis=0) | np.all(np.array(turn) <= 0, axis=0))


def _terms(x, y):
    return np.column_stack([np.ones_like(x), x, y, x * x, x * y, y * y])


def corrected_positions(truth: pd.DataFrame, shift: tuple[float, float]) -> pd.DataFrame:
    """The truth with each row's ``ra`` and ``dec`` through the shifted WCS, per epoch."""
    truth = truth.copy()
    sx, sy = shift
    if not (sx or sy):
        return truth
    ra_c = np.empty(len(truth))
    dec_c = np.empty(len(truth))
    for idx in truth.groupby(["exposure", "sca"]).indices.values():
        t = truth.iloc[idx]
        x, y = t["x"].to_numpy(), t["y"].to_numpy()
        terms = 6 if len(t) >= 12 else 3          # quadratic where the rows determine it, else affine
        design = _terms(x, y)[:, :terms]
        moved = _terms(x - sx, y - sy)[:, :terms]
        ra0 = t["ra"].to_numpy()[0]
        dra = (t["ra"].to_numpy() - ra0 + 180.0) % 360.0 - 180.0
        ra_c[idx] = ra0 + moved @ np.linalg.lstsq(design, dra, rcond=None)[0]
        dec_c[idx] = moved @ np.linalg.lstsq(design, t["dec"].to_numpy(), rcond=None)[0]
    truth["ra"], truth["dec"] = ra_c % 360.0, dec_c
    return truth


def _njy(mag: Any) -> np.ndarray:
    return 10 ** (0.4 * (NJY_ZERO_POINT - np.asarray(mag, float)))


def expected_change(truth: pd.DataFrame, images: pd.DataFrame, members: pd.DataFrame, frames: pd.DataFrame,
                    catalogue: pd.DataFrame | None) -> pd.DataFrame:
    """``truth`` with ``flux_njy``, ``reference_flux_njy``, ``reference_frames`` (how many of the reference's
    frames cover the source), ``reference_approximate`` and ``change_njy``.

    ``images`` gives each image its reference (``rfid``); ``members`` a reference's frames (``rfid``, ``rid``);
    ``frames`` each frame's ``rid``, ``exposure``, ``sca``, ``mjd`` and corners. ``catalogue`` holds the
    catalogue's rows. Without one, a source has the brightness (``mag_ab``) of the truth's own row for a frame,
    and none on a frame the truth has no row of it for. The change is null where the image has no reference or
    no frame of it covers the source.
    """
    out = truth.reset_index(drop=True)
    src = out.drop_duplicates("src_id").set_index("src_id")
    if catalogue is None:
        out["flux_njy"] = _njy(out["mag_ab"])
        seen = out.pivot_table(index="src_id", columns=IMAGE, values="flux_njy").reindex(src.index)
    else:
        rows = catalogue.set_index("src_id")
        if len(missing := src.index.difference(rows.index)):
            raise ValueError(f"{len(missing)} sources of the truth are not in the catalogue, {missing[0]} first")
        out["flux_njy"] = flux(rows.loc[out["src_id"]], out["mjd"].to_numpy())
        rows = rows.loc[src.index]

    # Each frame's sources, by its place in `frames`: whether it covers each, and the flux of those it covers.
    ra, dec = src["ra"].to_numpy(float), src["dec"].to_numpy(float)
    cover = np.zeros((len(frames), len(src)), dtype=bool)
    light = np.zeros((len(frames), len(src)))
    for i, frame in enumerate(frames.to_dict("records")):
        cover[i] = inside(frame, ra, dec)
        if catalogue is not None:
            light[i] = np.where(cover[i], flux(rows, frame["mjd"]), 0.0)
        elif (key := (frame["exposure"], frame["sca"])) in seen.columns:
            light[i] = np.where(cover[i], seen[key].fillna(0.0), 0.0)

    place = pd.Series(np.arange(len(frames)), index=frames["rid"])
    built = {rfid: place.loc[g].to_numpy() for rfid, g in members.groupby("rfid")["rid"]}
    column = pd.Series(np.arange(len(src)), index=src.index).loc[out["src_id"]].to_numpy()
    reference = out[IMAGE].merge(images[[*IMAGE, "rfid"]], on=IMAGE, how="left")["rfid"]
    n, total = np.zeros(len(out), dtype=int), np.zeros(len(out))
    for rfid, idx in reference.groupby(reference).indices.items():
        of = built.get(rfid, np.array([], dtype=int))
        n[idx], total[idx] = cover[of].sum(axis=0)[column[idx]], light[of].sum(axis=0)[column[idx]]
    out["reference_frames"] = n
    out["reference_flux_njy"] = np.divide(total, n, out=np.full(len(out), np.nan), where=n > 0)
    out["reference_approximate"] = n > 0
    out["change_njy"] = out["flux_njy"] - out["reference_flux_njy"]
    return out


def outcomes(rows: pd.DataFrame) -> np.ndarray:
    """Each row's outcome (:data:`OUTCOMES`), the first that holds.

    From ``not_searched``, ``difference``, ``detected``, ``alerted``, ``held``, ``packet_set`` (the image has one),
    ``can_trigger`` (the source's flags let it), and ``in_catalog`` and ``masked``, which are null where the
    run's files do not say.
    """
    listed, masked = rows["in_catalog"].astype("boolean"), rows["masked"].astype("boolean")

    def yes(value: pd.Series) -> np.ndarray:
        return value.fillna(False).to_numpy(bool)

    return np.select(
        [rows["not_searched"], ~rows["difference"], rows["alerted"] & rows["held"], rows["alerted"],
         rows["detected"] & (rows["packet_set"] | ~rows["can_trigger"]), rows["detected"],
         yes(listed), yes(masked), yes(~listed) & yes(~masked)],
        ["not_searched", "no_difference", "alerted_held", "alerted", "not_trigger", "unknown", "filtered", "masked",
         "not_detected"], "unknown")


def loosest_cut(scores: Any, n_images: int, target: float) -> tuple[float, float]:
    """The lowest cut ``t`` (``-inf`` for none, else one of the finite ``scores``) at which the alerts with a
    score above ``t`` number at most ``target`` an image, and that rate; when no cut reaches the target, the cut
    of the lowest rate any reaches. A null score fails every finite cut."""
    s = np.asarray(scores, dtype=float)
    finite = np.sort(s[np.isfinite(s)])
    cuts = np.concatenate([[-np.inf], np.unique(finite)])
    kept = np.concatenate([[len(s)], len(finite) - np.searchsorted(finite, cuts[1:], side="right")])
    rates = kept / n_images
    ok = np.flatnonzero(rates <= target)
    i = ok[0] if len(ok) else int(np.argmin(rates))
    return float(cuts[i]), float(rates[i])


def above(scores: Any, cut: float) -> np.ndarray:
    """Which scores pass the cut (``score > cut``); every one, a null included, when it is ``-inf``."""
    s = np.asarray(scores, dtype=float)
    return np.ones(len(s), dtype=bool) if np.isneginf(cut) else np.isfinite(s) & (s > cut)


def _fired(run: dict) -> pd.DataFrame:
    """A run's alerts (``alert_job``), each with its source's ``job``, ``sid``, position and score and its image."""
    alerts = run["alerts"][["job", "source_job", "sid"]].rename(columns={"job": "alert_job", "source_job": "job"})
    sources = run["sources"][["job", "sid", "expid", "sca", "ra", "dec", "rb"]]
    return alerts.merge(sources, on=["job", "sid"]).merge(run["images"][["expid", *IMAGE]], on=["expid", "sca"])


def _built_from(run: dict) -> dict[tuple, frozenset]:
    """Each image's reference as the set of images it was built from."""
    named = run["members"].merge(run["frames"][["rid", *IMAGE]], on="rid")
    of = {rfid: frozenset(zip(g["exposure"], g["sca"])) for rfid, g in named.groupby("rfid")}
    return {(e, s): of[r] for e, s, r in run["images"][[*IMAGE, "rfid"]].itertuples(index=False) if r in of}


def score(truth: pd.DataFrame, run: dict, catalogue: pd.DataFrame | None = None, twin: dict | None = None,
          radius_arcsec: float = 0.3, inspect: Callable | None = None) -> tuple[pd.DataFrame, pd.DataFrame]:
    """An injected run against its truth: one row an opportunity, and one row an image.

    ``run`` holds a run's rows, as ``scripts/completeness.py`` reads them:

    - ``id``, ``revision`` (its code) and ``trigger_flags`` (the SExtractor flags a trigger has);
    - ``images``: ``exposure``, ``sca``, ``expid``, ``job`` (the difference its alerts come from, null without one),
      ``image_digest``, ``rfid``, ``packet_job`` (null without a set), ``held``, ``noise_njy`` (one sigma for a
      point source), ``zptmag`` and, where the run's reference rule leaves images unsearched, ``not_searched``;
    - ``members`` and ``frames``: as :func:`expected_change` reads them;
    - ``sources``: the source sets (``job``, ``sid``, ``expid``, ``sca``, ``ra``, ``dec``, ``isdiffpos``,
      ``fluxfit``, ``flags``, ``rb``); ``alerts``: ``job``, ``source_job``, ``sid``.

    ``twin`` is the same for the run of the images as delivered. ``inspect(rows)`` answers, for the
    opportunities their difference (``difference_job``) has no source for, whether SExtractor listed one before the
    cuts and whether the position is masked, as two sequences; without it both are unknown.
    """
    images = run["images"]
    if "not_searched" not in images:
        images = images.assign(not_searched=False)
    truth = truth.reset_index(drop=True)
    for c in ("kind", "placement"):
        if c not in truth:
            truth[c] = "unstated"
    rows = expected_change(truth, images, run["members"], run["frames"], catalogue)
    own = ["expid", "job", "image_digest", "packet_job", "held", "noise_njy", "zptmag", "not_searched"]
    rows = rows.drop(columns=[c for c in own if c in rows]).merge(
        images[[*IMAGE, *own]].rename(columns={"job": "difference_job"}), on=IMAGE, how="left")
    rows["difference"], rows["packet_set"] = rows["difference_job"].notna(), rows["packet_job"].notna()
    for c in ("held", "not_searched"):
        rows[c] = rows[c].astype("boolean").fillna(False).astype(bool)
    change = rows["change_njy"]
    rows["control"] = (rows["kind"] == "steady") | (change.abs() <= rows["noise_njy"].fillna(0.0))
    rows["sign"] = np.where(rows["control"] | change.isna(), 0, np.sign(change)).astype(int)
    with np.errstate(divide="ignore"):
        rows["change_mag"] = NJY_ZERO_POINT - 2.5 * np.log10(change.abs())

    sources = run["sources"]
    fired = _fired(run)
    rows = match(rows, sources, radius_arcsec)
    rows = rows.merge(sources[["job", "sid", "fluxfit", "flags", "rb", "isdiffpos"]], on=["job", "sid"], how="left")
    rows = rows.merge(fired[["alert_job", "job", "sid"]], on=["job", "sid"], how="left")
    rows["detected"], rows["alerted"] = rows["job"].notna(), rows["alert_job"].notna()
    rows["can_trigger"] = rows["flags"] == run["trigger_flags"]
    sense = np.where(rows["isdiffpos"].astype("boolean").fillna(True), 1.0, -1.0)
    rows["measured_njy"] = rows["fluxfit"].astype(float) * sense * _njy(rows["zptmag"])

    listed, masked = (pd.array([pd.NA] * len(rows), dtype="boolean") for _ in range(2))
    if inspect is not None:
        lost = np.flatnonzero(rows["difference"] & ~rows["detected"])
        listed[lost], masked[lost] = inspect(rows.iloc[lost])
    rows["in_catalog"], rows["masked"] = listed, masked
    rows["outcome"] = outcomes(rows)

    positions = rows[["expid", "sca", "ra", "dec"]].assign(job=0, sid=0)
    fired["elsewhere"] = match(fired, positions, radius_arcsec)["offset_arcsec"].isna().to_numpy()
    per = _per_image(rows, images)
    per = _count(per, fired, {"alerts": None, "alerts_elsewhere": "elsewhere"})

    if twin is not None:
        delivered = _fired(twin)
        done = twin["images"][twin["images"]["job"].notna()]
        per = _count(per, delivered, {"twin_alerts": None})
        ours, theirs = _built_from(run), _built_from(twin)
        keys = list(zip(per["exposure"], per["sca"]))
        per["paired"] = [k in ours and ours[k] == theirs.get(k) for k in keys]
        for rate in RATES:
            cut, _ = loosest_cut(delivered["rb"], len(done), rate)
            rows[f"alerted_{rate}"] = rows["alerted"] & above(rows["rb"], cut)
            per[f"cut_{rate}"] = cut
            fired["passes"], delivered["passes"] = above(fired["rb"], cut), above(delivered["rb"], cut)
            per = _count(per, rows[~rows["control"]], {f"recovered_{rate}": f"alerted_{rate}"})
            per = _count(per, fired, {f"alerts_{rate}": "passes"})
            per = _count(per, delivered, {f"twin_alerts_{rate}": "passes"})
        rows = rows.merge(per[[*IMAGE, "paired"]], on=IMAGE, how="left")
        there = set(zip(done["exposure"], done["sca"]))
        absent = [k not in there for k in keys]
        per.loc[absent, [c for c in per if c.startswith("twin_alerts")]] = np.nan

    # No alert was to be made of an image not searched: it has no count of them, rather than none.
    per.loc[per["outcome_not_searched"] > 0, [c for c in per if c.split("_")[0] in ("alerts", "recovered")]] = np.nan
    named = {"run": run["id"], "revision": run["revision"],
             "catalogue_version": truth["catalogue_version"].iloc[0] if "catalogue_version" in truth else None}
    rows = rows.drop(columns=["can_trigger", "packet_set", "in_catalog", "masked", "isdiffpos", "catalogue_version",
                              "not_searched"],
                     errors="ignore").rename(columns={"job": "source_job"})
    return rows.assign(**named), per.assign(**named)


def score_image(image: tuple[str, int], truth: pd.DataFrame, beside: pd.DataFrame, run: dict, twin: dict | None = None,
                radius_arcsec: float = 0.3, inspect: Callable | None = None) -> tuple[pd.DataFrame, dict]:
    """One injected image, its exposure's name and SCA, against its ``truth``: its opportunities, as :func:`score`
    gives them, and of its delivered ``twin`` the real-bogus score of each alert (``twin_alerts``) and whether its
    reference was built from the same frames (``same_reference``, null where a side has none); both null without one.

    ``beside`` is the truth of the reference's other frames, which gives a source's flux at each: there is no
    catalogue. ``run`` and ``twin`` are as :func:`score` reads them, of this image.
    """
    rows = truth
    if len(truth):
        known = pd.concat([truth, beside], ignore_index=True)
        # A source that gives no light on a frame has no magnitude there: its flux is zero, not unknown.
        rows, _ = score(known.assign(mag_ab=known["mag_ab"].astype(float).fillna(np.inf)), run, None, None, radius_arcsec, inspect)
        rows = rows[(rows["exposure"] == image[0]) & (rows["sca"] == image[1])]
    if twin is None:
        return rows, {"twin_alerts": None, "same_reference": None}
    ours, theirs = _built_from(run).get(image), _built_from(twin).get(image)
    return rows, {"twin_alerts": _fired(twin)["rb"].tolist(),
                  "same_reference": ours == theirs if ours and theirs else None}


def _count(per: pd.DataFrame, table: pd.DataFrame, columns: dict[str, str | None]) -> pd.DataFrame:
    """``per`` with, for each name of ``columns``, how many of an image's rows of ``table`` there are, or for how
    many the column it names is true."""
    keys = pd.MultiIndex.from_frame(per[IMAGE])
    for name, column in columns.items():
        kept = table if column is None else table[table[column].astype(bool)]
        per[name] = kept.groupby(IMAGE).size().reindex(keys, fill_value=0).to_numpy()
    return per


def _per_image(rows: pd.DataFrame, images: pd.DataFrame) -> pd.DataFrame:
    """One row an image of the truth or with a difference of the run: its opportunities by kind, by placement and
    by outcome, each summing to ``opportunities``, and its controls."""
    made = images[images["job"].notna()]
    per = pd.concat([rows[IMAGE], made[IMAGE]]).drop_duplicates().sort_values(IMAGE).reset_index(drop=True)
    per = per.merge(images[[*IMAGE, "expid", "job", "image_digest", "packet_job", "held", "rfid"]]
                    .rename(columns={"job": "difference_job"}), on=IMAGE, how="left")
    per = _count(per, rows, {"opportunities": None})
    for column, names in (("kind", KINDS), ("placement", PLACEMENTS), ("outcome", OUTCOMES)):
        for name in [*names, *sorted(set(rows[column]) - set(names))]:
            per = _count(per, rows[rows[column] == name], {f"{column}_{name}": None})
    controls = rows[rows["control"]]
    return _count(per, controls, {"controls": None, "controls_detected": "detected",
                                  "controls_alerted": "alerted"})


def summary(rows: pd.DataFrame, by: tuple[str, ...] = ("kind", "placement", "change_bin")) -> pd.DataFrame:
    """The opportunities counted by ``by``, controls apart from the rest (``control``).

    ``change_bin`` is the bright edge of the half magnitude of the expected change; null for a change that is
    null or zero. Each row has its ``opportunities``, its outcomes, which sum to them, how many were ``detected`` (in
    the source set) and ``alerted`` (an alert was made, held or not) and, where the score had a twin, alerted
    above each cut (``alerted_10``, ``alerted_100``), with each of those as a share (``share_``) of the opportunities
    on images searched.
    """
    rows = rows.assign(change_bin=(np.floor(rows["change_mag"] / BIN) * BIN).where(np.isfinite(rows["change_mag"])))
    found = ["detected", "alerted", *(c for r in RATES if (c := f"alerted_{r}") in rows)]
    for name in OUTCOMES:
        rows[f"outcome_{name}"] = rows["outcome"] == name
    grouped = rows.groupby(["control", *by], dropna=False)
    out = grouped[[f"outcome_{n}" for n in OUTCOMES] + found].sum().astype(int)
    out.insert(0, "opportunities", grouped.size())
    for c in found:
        out[f"share_{c}"] = out[c] / (out["opportunities"] - out["outcome_not_searched"])
    return out.reset_index()


def half_recovered(rows: pd.DataFrame, found: str) -> float | None:
    """The expected change, in AB, at which half of ``rows`` are ``found`` (a true or false column): between the
    centres of the two half magnitudes the share falls through one half across, the faintest such pair; none where
    it never does."""
    bins = summary(rows[rows["outcome"] != "not_searched"], ("change_bin",)).groupby("change_bin")[["opportunities", found]].sum()
    at, share = bins.index.to_numpy(float) + BIN / 2, (bins[found] / bins["opportunities"]).to_numpy(float)
    falls = [i for i in range(len(at) - 1) if at[i + 1] - at[i] == BIN and share[i] >= 0.5 > share[i + 1]]
    if not falls:
        return None
    i = falls[-1]
    return float(at[i] + BIN * (share[i] - 0.5) / (share[i] - share[i + 1]))


def report(rows: pd.DataFrame, twin_alerts: Any, images: int) -> dict:
    """What the opportunities ``rows`` of ``images`` paired images say, ``twin_alerts`` the real-bogus scores of every
    alert of their delivered twins, which stand in for false ones.

    ``rows`` has ``kind``, ``placement``, ``change_njy``, ``control``, ``outcome``, ``detected``, ``alerted``, ``rb`` and
    ``measured_njy``. ``cuts`` are those that leave the twins each of :data:`RATES` alerts an image, with the rate left.
    ``recovery`` counts the opportunities with a change to find, by kind, by placement and by half magnitude of it, and
    how many were ``detected``, ``alerted`` with no cut and alerted above each (``alerted_100``, ``alerted_10``);
    ``half`` is the change at which half are; ``flux`` the measured over the expected change of those detected, and
    ``steady`` the steady sources and their alerts. An opportunity ``not_searched`` is in none of it, and ``images``
    is the caller's to count without such images.
    """
    rows = rows[rows["outcome"] != "not_searched"]
    cuts = {rate: loosest_cut(twin_alerts, images, rate) for rate in RATES}
    found = ["detected", "alerted", *(f"alerted_{rate}" for rate in sorted(RATES, reverse=True))]
    with np.errstate(divide="ignore"):
        rows = rows.assign(change_mag=NJY_ZERO_POINT - 2.5 * np.log10(rows["change_njy"].astype(float).abs()),
                           **{f"alerted_{rate}": rows["alerted"] & above(rows["rb"], cut) for rate, (cut, _) in cuts.items()})
    sought, steady = rows[~rows["control"]], rows[rows["kind"] == "steady"]

    def counts(of: pd.DataFrame) -> dict:
        return {"opportunities": len(of), **{f: int(of[f].sum()) for f in found}}

    def table(by: str) -> list[dict]:
        if sought.empty:
            return []
        return [{by: None if pd.isna(r[by]) else r[by], **{c: int(r[c]) for c in ("opportunities", *found)}}
                for r in summary(sought, (by,)).to_dict("records")]
    ratio = (sought["measured_njy"] / sought["change_njy"])[sought["detected"]].astype(float).dropna()
    low, middle, high = np.percentile(ratio, [16, 50, 84]).tolist() if len(ratio) else (None, None, None)
    return {"images": images, "twin_alerts_an_image": len(twin_alerts) / images,
            "cuts": {rate: {"above": None if np.isneginf(cut) else cut, "twin_alerts_an_image": left}
                     for rate, (cut, left) in cuts.items()},
            "recovery": {"all": counts(sought), **{by: table(by) for by in ("kind", "placement", "change_bin")}},
            "half": {f: half_recovered(sought, f) if len(sought) else None for f in found},
            "flux": {"detected": len(ratio), "p16": low, "p50": middle, "p84": high,
                     "within_10_percent": int(((ratio - 1).abs() <= 0.1).sum())},
            "steady": counts(steady)}
