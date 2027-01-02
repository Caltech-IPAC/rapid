"""The injected-score duty: each pair of images of a label that has an injected side, scored as it finishes, and what
a label's scores say.

What it keeps
-------------
A pair is one arrival's image on the two sides of one label (:mod:`rapidpipe.vpo.products`, "The injected side"). Once
each side has ended, finished, failed or not searched, the duty follows every synthetic source the injected image covers
to its outcome (:mod:`rapidpipe.science.injection.score`) and keeps:

- a row of ``pair_scores``: when it was scored, why it is ``unpaired`` if it is, and the real-bogus scores of the
  delivered image's alerts;
- a row of ``opportunity_scores`` for each source: its kind and placement, its expected change against the
  reference's frames, whether it is a control, its outcome, detected, alerted, its real-bogus score and measured flux.

An injected image with no product is scored as the package scores a frame without one: every opportunity a loss. What a
pair's two ends make of it is :data:`PAIRINGS`: paired, or in no rate, with why. So is a pair whose two references were
not built from the same frames, which the products duty does not let happen.

Under the reference rule ``doubling`` an image can end not searched. A pair not searched on either side is recorded as
such and is counted apart from the unpaired; one searched on one side alone is unpaired, with the other's reason. An
injected image that was not searched has no opportunity kept and its truth is not opened: there is no search to follow.
A pair's score is of its searches, whenever it is made: a history difference, which takes a search's bindings and changes
neither side's end, changes nothing of it (:mod:`rapidpipe.vpo.run_rows`).

An arrival with no injected side (``[reference.generations] injected_at_second_pass``; :mod:`rapidpipe.vpo.products`,
"Under the rule doubling") is no pair and is waited for by none: the report counts it so, and not as in work.

A pair has one score. Its row holds both sides' ``changed_at`` as the admissions row had them when it was read; where
either differs now, a side was tried again since, and the pair is scored again and its rows replaced, in one
transaction. A retired label's pairs are scored too: its last ones end as it is closed.

It alone reads the truth
------------------------
The truth is the Parquet file beside each injected copy (``injected_copies.truth_url``). No stage and no other duty
opens one. A source's flux at the reference's frames is read from the truth beside the copy of each.

One pass
--------
The pairs owed, the last to end first, until none is left or :data:`SECONDS` have gone. One that cannot be scored is
named under ``failing``, holds no other and is met again by the next pass; being taken last to end first, it never
stands before a new one. One pass runs at a time (:func:`rapidpipe.vpo.products.only_pass`).

``did``: ``scored``, the pairs recorded, and, of those, ``unpaired`` and, when there are any, ``not_searched``;
``opportunities`` (rows written); ``failing``; ``backlog``, the pairs
ended and not scored, and ``oldest_hours``, the oldest's age from its later side's end.

The report
----------
:func:`report` is what ``rapidpipe vpo score LABEL`` prints and, after its own line, ``vpo current LABEL``, for the
label and for the one it replaces: figures over the pairs whose score is up to date. The real-bogus cuts are worked out
there, over those pairs, and kept nowhere. It is no gate: nothing reads it but a person.
"""

from __future__ import annotations

import contextlib
import datetime
import functools
import math
import time
from typing import Any

from rapidpipe.vpo import failing, products
from rapidpipe.vpo.store import Store

WHO = "rapidpipe-vpo-injected-score"
#: Seconds after which a pass starts no other pair: under the duty's interval, so a backlog never makes it look stopped.
SECONDS = 240
#: The match radius, as ``scripts/completeness.py`` has it.
RADIUS_ARCSEC = 0.3
NOT_SEARCHED = products.NOT_SEARCHED
ENDED = ("finished", "failed", NOT_SEARCHED)
#: Why a pair is in no rate. ``NEITHER`` is no fault: the rule searches neither image.
NEITHER = "not searched on either side"
NO_TWIN = "its delivered side failed"
DELIVERED_ALONE = "its injected side was not searched and its delivered side was"
INJECTED_ALONE = "its delivered side was not searched and its injected side was"
INJECTED_FAILED = "its delivered side was not searched and its injected side failed"
UNLIKE = "the two sides' references are not built from the same frames"
#: What a pair is by how its delivered side and its injected side ended: None, paired and scored, or why it is not.
PAIRINGS = {
    ("finished", "finished"): None, ("finished", "failed"): None, ("finished", NOT_SEARCHED): DELIVERED_ALONE,
    ("failed", "finished"): NO_TWIN, ("failed", "failed"): NO_TWIN, ("failed", NOT_SEARCHED): NO_TWIN,
    (NOT_SEARCHED, "finished"): INJECTED_ALONE, (NOT_SEARCHED, "failed"): INJECTED_FAILED,
    (NOT_SEARCHED, NOT_SEARCHED): NEITHER}
#: What is kept of an opportunity.
COLUMNS = ("src_id", "kind", "placement", "control", "detected", "alerted", "outcome", "change_njy", "measured_njy", "rb")
#: A pair ``a`` (admissions) whose score ``s`` is of both sides as they stand.
UP_TO_DATE = "s.changed_at = a.changed_at AND s.injected_changed_at = a.injected_changed_at"


class Record:
    """The labels, their admissions and the two score tables, on ``conn``. Each call commits."""

    def __init__(self, conn: Any):
        self.conn = conn

    def rows(self, sql: str, params: tuple = ()) -> list[dict]:
        with self.conn.cursor() as cur:
            cur.execute(sql, params)
            names = [d[0] for d in cur.description]
            found = [dict(zip(names, r)) for r in cur.fetchall()]
        self.conn.commit()
        return found

    def owed(self) -> list[dict]:
        """The pairs ended and without an up-to-date score, the last to end first."""
        return self.rows(
            "SELECT a.label, a.file_set, a.state, a.injected_state, a.reason, a.injected_reason, a.changed_at,"
            " a.injected_changed_at, v.run, v.injected_run, v.injected AS version, c.truth_url, greatest(coalesce(a.finished_at, a.changed_at),"
            " coalesce(a.injected_finished_at, a.injected_changed_at)) AS ended"
            " FROM processing_versions v JOIN admissions a ON a.label = v.label"
            " LEFT JOIN injected_copies c ON c.version = v.injected AND c.file_set = a.file_set AND c.delivered = a.delivered"
            " LEFT JOIN pair_scores s ON s.label = a.label AND s.file_set = a.file_set"
            " WHERE v.injected_run IS NOT NULL AND a.state = ANY (%s) AND a.injected_state = ANY (%s)"
            f" AND (s.label IS NULL OR NOT ({UP_TO_DATE})) ORDER BY ended DESC, a.label, a.file_set", (list(ENDED), list(ENDED)))

    def truths(self, version: str, rids: list[int]) -> list[str]:
        """The truth beside the copy that each of the L2 rows ``rids`` was taken in from."""
        return [r["truth_url"] for r in self.rows(
            "SELECT c.truth_url FROM l2files l JOIN jobs j ON j.id = l.job JOIN injected_copies c ON c.version = %s"
            " AND c.file_set = j.scope ->> 'file' AND c.copy_url = j.scope ->> 'source' WHERE l.rid = ANY (%s) ORDER BY 1",
            (version, rids))]

    def expid(self, run: int, exposure: str) -> int | None:
        """The id of an exposure in a run's dataset."""
        found = self.rows("SELECT x.expid FROM exposure_ids x JOIN runs r ON r.dataset = x.dataset WHERE r.id = %s AND x.name = %s",
                          (run, exposure))
        return found[0]["expid"] if found else None

    def write(self, row: dict, unpaired: str | None, twin_alerts: list | None, opportunities: list[tuple],
              now: datetime.datetime) -> None:
        """The pair's score, in the place of any it had."""
        from psycopg2.extras import execute_values
        key = (row["label"], row["file_set"])
        with self.conn.cursor() as cur:
            for table in ("opportunity_scores", "pair_scores"):
                cur.execute(f"DELETE FROM {table} WHERE label = %s AND file_set = %s", key)
            cur.execute("INSERT INTO pair_scores (label, file_set, scored_at, changed_at, injected_changed_at, unpaired, twin_alerts)"
                        " VALUES (%s, %s, %s, %s, %s, %s, %s::real[])",
                        (*key, now, row["changed_at"], row["injected_changed_at"], unpaired, twin_alerts))
            execute_values(cur, f"INSERT INTO opportunity_scores (label, file_set, {', '.join(COLUMNS)}) VALUES %s",
                           [(*key, *o) for o in opportunities])
        self.conn.commit()


class Scorer:
    """One pair of images read, from the database and the store, and scored."""

    def __init__(self, record: Record):
        self.record, self._client = record, None
        #: A frame's truth is read for each image differenced against a reference it is in.
        self.truth = functools.lru_cache(maxsize=4096)(self._truth)

    def _truth(self, url: str) -> Any:
        from rapidpipe.foundation.published import read_file
        from rapidpipe.products import storage
        if self._client is None and url.startswith("s3://"):
            self._client = storage.s3_client()
        return read_file(url, client=self._client).to_pandas()

    def __call__(self, row: dict) -> tuple[str | None, list | None, list[tuple]]:
        """The pair's ``unpaired``, its delivered image's alerts and its opportunities, as they are kept."""
        import pandas as pd

        from rapidpipe.foundation.loop import stem_ids
        from rapidpipe.science.injection import score
        from rapidpipe.vpo import run_rows
        why = pairing(row)
        if row["injected_state"] == NOT_SEARCHED:
            return why, None, []
        if row["truth_url"] is None:
            raise ValueError("no injected copy of it is recorded, so there is no truth")
        image = (row["file_set"].rsplit("_", 2)[0], int(stem_ids(row["file_set"])["sca"]))

        def side(run: int) -> dict:
            expid = self.record.expid(run, image[0])
            return run_rows.load(self.record.conn, run, set() if expid is None else {expid}, image[1])
        injected = side(row["injected_run"])
        twin = side(row["run"]) if row["state"] == "finished" else None
        shift = tuple(injected["settings"]["intake"].get("crpix_shift", (0.0, 0.0)))
        truth = self.truth(row["truth_url"])
        others = [self.truth(u) for u in self.record.truths(row["version"], [int(r) for r in injected["frames"]["rid"]])
                  if u != row["truth_url"]]
        beside = pd.concat(others, ignore_index=True) if others else truth.iloc[:0]
        rows, of_twin = score.score_image(image, score.corrected_positions(truth, shift), beside, injected, twin, RADIUS_ARCSEC,
                                          run_rows.inspector(injected["files"], RADIUS_ARCSEC))
        unpaired = why or (UNLIKE if of_twin["same_reference"] is False else None)
        alerts = of_twin["twin_alerts"]
        return (unpaired, None if alerts is None else [_null(a) for a in alerts],
                [tuple(map(_null, o)) for o in rows[list(COLUMNS)].itertuples(index=False, name=None)] if len(rows) else [])


def pairing(row: dict) -> str | None:
    """What :data:`PAIRINGS` says of a pair ended, with the planner's reason where one side alone was searched."""
    why = PAIRINGS[row["state"], row["injected_state"]]
    reason = {DELIVERED_ALONE: row["injected_reason"], INJECTED_ALONE: row["reason"]}.get(why)
    return f"{why}: {reason}" if reason else why


def _null(value: Any) -> Any:
    """A value as the database takes it: a Python one, and null for one that is not a number."""
    value = value.item() if hasattr(value, "item") else value
    return None if isinstance(value, float) and not math.isfinite(value) else value


def run(record: Any, scorer: Any, dry: bool, now: datetime.datetime | None = None, seconds: float = SECONDS) -> dict:
    """One pass against ``record`` (:class:`Record`) with ``scorer`` (:class:`Scorer`, or a test's): see the module's text."""
    now = now or datetime.datetime.now(datetime.timezone.utc)
    owed = record.owed()
    if dry:
        return {"would_score": len(owed), "failing": {}, **_backlog(owed, now)}
    started, did, failed = time.monotonic(), {"scored": 0, "unpaired": 0, "opportunities": 0}, []
    for row in owed:
        if time.monotonic() - started >= seconds:
            break
        try:
            unpaired, twin_alerts, opportunities = scorer(row)
            record.write(row, unpaired, twin_alerts, opportunities, now)
        except Exception as exc:  # noqa: BLE001 - one pair's failure holds no other
            record.conn.rollback()
            failed.append(f"{type(exc).__name__}: {exc}")
            continue
        did["scored"] += 1
        if unpaired == NEITHER:                 # a label at "once" never has one, and is not told of it
            did["not_searched"] = did.get("not_searched", 0) + 1
        else:
            did["unpaired"] += unpaired is not None
        did["opportunities"] += len(opportunities)
    return {**did, "failing": failing.summary(failed), **_backlog(record.owed(), now)}


def _backlog(owed: list[dict], now: datetime.datetime) -> dict:
    return {"backlog": len(owed),
            "oldest_hours": round(max((now - r["ended"]).total_seconds() for r in owed) / 3600, 1) if owed else None}


def work(store: Store, dry: bool) -> dict:
    """One pass of the duty (the VPO's ``work``): see the module's text. Beside another pass it does nothing, and
    says what is outstanding."""
    from rapidpipe.db.connection import connect

    def connection() -> Any:
        return connect(application_name=WHO)
    with contextlib.nullcontext(True) if dry else products.only_pass(connection, WHO) as mine, connection() as conn:
        record = Record(conn)
        if not mine:
            return {"nothing_done": "another pass is running", "failing": {},
                    **_backlog(record.owed(), datetime.datetime.now(datetime.timezone.utc))}
        return run(record, Scorer(record), dry)


# --- what a label's scores say -----------------------------------------------------------------------

def report(conn: Any, label: str) -> dict | None:
    """The score of ``label``: its ``pairs`` by what became of them (``not_searched``, on either side, and ``no injected
    side``, each when there are any) and, over the paired ones, :func:`rapidpipe.science.injection.score.report`'s figures under ``score``
    (none without a paired one). None for a label with no injected side; ``ValueError`` for no label."""
    import pandas as pd

    from rapidpipe.science.injection import score
    record = Record(conn)
    found = record.rows("SELECT run, injected_run, injected FROM processing_versions WHERE label = %s", (label,))
    if not found:
        raise ValueError(f"there is no label {label}")
    if found[0]["injected_run"] is None:
        return None
    pairs = record.rows(f"SELECT a.file_set, coalesce({UP_TO_DATE}, false) AS scored, s.unpaired, s.twin_alerts,"
                        " a.state = ANY (%s) AND coalesce(a.injected_state = ANY (%s), false) AS ended,"
                        f" {products.has_side('a', 'r')} AS has_side"
                        " FROM admissions a JOIN processing_versions v ON v.label = a.label JOIN runs r ON r.id = v.run"
                        " LEFT JOIN pair_scores s ON s.label = a.label AND s.file_set = a.file_set"
                        " WHERE a.label = %s", (list(ENDED), list(ENDED), label))
    scored = [p for p in pairs if p["scored"]]
    paired = [p for p in scored if p["unpaired"] is None]
    unpaired = [p["unpaired"] for p in scored if p["unpaired"] not in (None, NEITHER)]
    neither = len(scored) - len(paired) - len(unpaired)
    sideless = sum(not p["has_side"] for p in pairs)
    out = {"label": label, **found[0], "pairs": {
        "admitted": len(pairs), "paired": len(paired), **({"not_searched": neither} if neither else {}),
        **({products.NO_SIDE: sideless} if sideless else {}),
        "unpaired": {why: unpaired.count(why) for why in sorted(set(unpaired))},
        "unscored": {"ended": sum(p["ended"] and not p["scored"] for p in pairs), "in work": sum(p["has_side"] and not p["ended"] for p in pairs)}},
        "score": None}
    if paired:
        rows = pd.DataFrame(record.rows(f"SELECT {', '.join(COLUMNS)} FROM opportunity_scores WHERE label = %s AND file_set = ANY (%s)",
                                        (label, [p["file_set"] for p in paired])), columns=list(COLUMNS))
        rows = rows.astype({"control": bool, "detected": bool, "alerted": bool, "change_njy": float, "measured_njy": float, "rb": float})
        out["score"] = score.report(rows, [a for p in paired for a in p["twin_alerts"] or []], len(paired))
    return out


def _share(row: dict, name: str) -> str:
    return f"{row[name]} ({row[name] / row['opportunities']:.3f})" if row["opportunities"] else "0"


def text(said: dict) -> str:
    """:func:`report`'s answer as ``vpo score`` prints it."""
    pairs, figures = said["pairs"], said["score"]
    lines = [f"score of {said['label']}: run {said['run']} and its injected side, run {said['injected_run']}, at catalogue version"
             f" {said['injected']}",
             f"pairs: {pairs['admitted']} admitted, {pairs['paired']} paired and scored,"
             + (f" {pairs['not_searched']} {NEITHER}," if "not_searched" in pairs else "")
             + (f" {pairs[products.NO_SIDE]} with {products.NO_SIDE}," if products.NO_SIDE in pairs else "")
             + f" {sum(pairs['unpaired'].values())} unpaired"
             + "".join(f" ({n}: {why})" for why, n in pairs["unpaired"].items())
             + f", {sum(pairs['unscored'].values())} unscored ({pairs['unscored']['ended']} ended, {pairs['unscored']['in work']} in work)"]
    if figures is None:
        return "\n".join([*lines, "no pair is paired and scored: there is no rate to give"])
    names = {"detected": "detected", "alerted": "alerted"} | {f"alerted_{r}": f"at {r}" for r in sorted(figures["cuts"], reverse=True)}
    cuts = "; ".join(f"at {rate}, " + ("no cut" if c["above"] is None else f"above {c['above']:.4f}") + f" ({c['twin_alerts_an_image']:.1f} left)"
                     for rate, c in sorted(figures["cuts"].items(), reverse=True))
    lines += [f"the delivered side: {figures['twin_alerts_an_image']:.1f} alerts an image over the {figures['images']} paired images;"
              " its alerts stand in for false ones",
              f"real-bogus cuts, by the delivered side's alerts an image they leave: {cuts}", "",
              "recovered, of the opportunities with a change to find:"]
    table = [["", "opportunities", *names.values()]]
    recovery = figures["recovery"]
    table.append(["all", str(recovery["all"]["opportunities"]), *(_share(recovery["all"], n) for n in names)])
    for by in ("kind", "placement", "change_bin"):
        for row in recovery[by]:
            of = row[by] if by != "change_bin" else "change not known" if row[by] is None else f"AB {row[by]:.1f} to {row[by] + 0.5:.1f}"
            table.append([of, str(row["opportunities"]), *(_share(row, n) for n in names)])
    table.append(["half recovered, AB", "", *("none" if (h := figures["half"][n]) is None else f"{h:.2f}" for n in names)])
    widths = [max(len(r[i]) for r in table) for i in range(len(table[0]))]
    lines += ["  ".join([r[0].ljust(widths[0]), *(c.rjust(w) for c, w in zip(r[1:], widths[1:]))]).rstrip() for r in table]
    flux, steady = figures["flux"], figures["steady"]
    lines += ["", "measured over expected flux of those detected: " + (
        f"median {flux['p50']:.3f}, 16 to 84 % {flux['p16']:.3f} to {flux['p84']:.3f}, within 10 % {flux['within_10_percent']}"
        f" of {flux['detected']}" if flux["detected"] else "none detected"),
        f"steady sources: {steady['alerted']} alerted, of {steady['opportunities']} opportunities"]
    return "\n".join(lines)
