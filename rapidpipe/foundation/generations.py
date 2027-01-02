"""The reference rule ``doubling``: a tile's reference built in generations, and what each image is searched against.

Under ``[reference.generations] rule = "once"`` (the base's, and what a run stored without the key
means) none of this applies: a tile and filter has one reference, never rebuilt, and every image is
differenced against it.

Under ``"doubling"`` the passes that reach a tile's reference in one filter are put in the order they
ended (:func:`passes_on_tile`). Generation n of the tile, for n = 1, 2, 4, 8 and so on, is a reference
whose frames come from the first n of them and no other. It is due once the n-th has been quiet for
:data:`QUIET_DAYS`, and the generations are built one at a time, lowest first, each replacing the last
as the tile's official reference (:func:`due_generation`). An image is searched against the one
generation made from the earlier passes that count for it, and no other, or is not searched
(:func:`search_of`). Once a tile has no generation left to build, each settled image whose official
difference is against another reference is owed a history difference against the newest
(:func:`history_owed`); with ``history_needs_another_pass``, only where that one holds a frame of a pass
other than the image's own. A search the difference stage refused, its reference covering too little of the
frame, leaves its image not searched (:data:`FRAME_NOT_COVERED`).

A label's injected side takes none of these decisions: it builds the generations its delivered side built
(:class:`Handed`, :func:`due_handed`) and searches each image against the one its delivered twin is
searched against (:func:`search_handed`), so the two sides of a pair are searched against the same frames.
With ``injected_at_second_pass`` the injected side of a tile begins at the tile's second pass
(:func:`seen_again`): until then no generation of it is handed over.

With ``[reference.generations] replay_step_days`` a run works its frames in the order they were taken, in
steps of that length from its earliest (:func:`step_end`): its planner plans as it would have at the end of
a step, from the frames taken before then. Each job it makes carries that clock in its scope, which is how
the clock is kept (:func:`recorded_clock`). With ``replay_areas`` too it keeps one for each connected piece of
sky (:func:`connected`), all on the run's one grid of steps.

Everything here is a decision from its arguments: no database, no clock and no settings are read.
Times are MJD (UTC), as ``l2files.mjdobs``. The planner that calls them is
:mod:`rapidpipe.foundation.loop`.
"""

from __future__ import annotations

import dataclasses
import math
from typing import Any, Callable, Collection, Iterable, Mapping, Sequence

#: ``[reference.generations] rule``'s values.
ONCE, DOUBLING = "once", "doubling"
RULES = (ONCE, DOUBLING)

#: How long after its newest frame a pass is taken to have ended [days]: 12 hours. It closes a pass
#: before the next of the one field observed daily begins, 18 hours after the last.
QUIET_DAYS = 0.5

#: :func:`recorded_clock`'s answer for a run whose replay has reached the time now.
PRESENT = math.inf

#: A survey pass: program, execution plan and pass number, as the SOC's file name gives them.
PassId = tuple[int, int, int]
#: An L2 row's key: ``(expid, sca, fid)``.
L2Key = tuple[int, int, int]
#: The frames the planner's selection takes from a tile's first n passes, each ``(expid, sca, job)``,
#: and why their estimated coverage is refused, ``None`` when it is not.
Choice = tuple[Sequence[tuple[int, int, int]], str | None]

#: :func:`search_of`'s states.
SEARCH, WAITS, NOT_SEARCHED = "search", "waits", "not_searched"
#: A difference job's ``purpose``, beside :data:`SEARCH`: the one that remakes a settled image's
#: difference against its tile's newest reference, from which no packet is made.
HISTORY = "history"
#: Why an image is not searched.
NO_EARLIER_PASS = "no earlier pass"
SHORT_OF_COVERAGE = "the generation of its earlier passes is short of coverage"
NO_SUCH_GENERATION = "no generation was built from exactly its earlier passes"
#: The planner's own, of an image :func:`search_of` would now search: it had none when its history was made.
ALREADY_HISTORY = "an earlier pass arrived after its history difference was made"
#: The planner's, of an image whose search the difference stage refused (``[difference] reference_covered_fraction_min``).
FRAME_NOT_COVERED = "its reference covers too little of its frame"
#: An injected image's, beside its delivered twin's own reason: why it cannot follow the twin.
TWIN_NOT_TAKEN_IN = "its delivered twin failed its intake"
TWINS_REFERENCE_FAILED = "the reference its delivered twin waited for failed"
FRAME_LOST = "a frame of its generation failed its intake"


@dataclasses.dataclass(frozen=True)
class Pass:
    """One pass as it reaches one tile's reference: its first and newest candidate frames' ``mjdobs``
    and the keys of all of them."""

    id: PassId
    first: float
    last: float
    keys: frozenset[L2Key]


@dataclasses.dataclass(frozen=True)
class Generation:
    """One reference job of a tile and filter built as a generation: its ``n``, the ``passes`` its
    frames were allowed to come from, and the ``frames`` it was given, each ``(expid, sca)``.

    ``official`` while it holds the tile's ``refimages`` binding; ``refused`` when the reference stage
    failed it for want of coverage. Neither: it was official and a later generation replaced it.
    """

    job: int
    n: int
    passes: frozenset[PassId]
    frames: frozenset[tuple[int, int]]
    official: bool = False
    refused: bool = False


@dataclasses.dataclass(frozen=True)
class Search:
    """What an image is searched against: ``state`` is :data:`SEARCH` with the reference's ``job``,
    :data:`WAITS` for generation ``n``, or :data:`NOT_SEARCHED` with the ``reason``."""

    state: str
    n: int | None = None
    job: int | None = None
    reason: str | None = None


@dataclasses.dataclass(frozen=True)
class Difference:
    """One difference job made under the rule: its image's ``key``, its ``purpose`` (:data:`SEARCH` or
    :data:`HISTORY`), its reference's ``n`` and the ``reference`` job it was given."""

    key: L2Key
    purpose: str
    n: int
    reference: int


@dataclasses.dataclass(frozen=True)
class HandedGeneration:
    """A generation the delivered side built: its allowed ``passes`` and its ``frames``, each the exposure's
    name and the detector, since the two sides number their exposures apart; and the replay ``clock`` [MJD] its job
    carried, ``None`` for one planned at the time now."""

    passes: frozenset[PassId]
    frames: frozenset[tuple[str, int]]
    clock: float | None = None


@dataclasses.dataclass(frozen=True)
class Handed:
    """What a label's injected side is handed of its delivered side, to follow it.

    Parameters
    ----------
    generations : mapping
        ``(field, fid)`` to the tile's generations that are or were official, by n; with
        ``injected_at_second_pass``, of the tiles seen again alone.
    searches : mapping
        What each delivered image is searched against, by exposure name, detector and filter id. No entry
        for one still to be taken in; not searched for one that never will be, and for one waiting on a
        reference that failed.
    building : frozenset
        The tiles the delivered side may still build a generation of, where its clock stands on each.
    clocks : mapping or None
        Where the delivered side's replay clock stands on each tile: an MJD, :data:`PRESENT` once it has reached the
        time now, ``None`` before its first step. ``None`` for a delivered side that replays nothing.
    first : float
        The time [MJD] the delivered side's steps are counted from, its earliest row's.
    """

    generations: Mapping[tuple[int, int], Mapping[int, HandedGeneration]]
    searches: Mapping[tuple[str, int, int], Search]
    building: frozenset[tuple[int, int]]
    clocks: Mapping[int, float | None] | None = None
    first: float = 0.0


def rule_of(settings: Mapping[str, Any]) -> str:
    """A run's ``[reference.generations] rule``; :data:`ONCE` for a body stored without it."""
    return ((settings.get("reference") or {}).get("generations") or {}).get("rule", ONCE)


def replay_step(settings: Mapping[str, Any]) -> float:
    """A run's ``[reference.generations] replay_step_days``; 0, no replay, for a body stored without it."""
    return float(((settings.get("reference") or {}).get("generations") or {}).get("replay_step_days", 0.0))


def replay_areas(settings: Mapping[str, Any]) -> bool:
    """A run's ``[reference.generations] replay_areas``; false, one clock, for a body stored without it."""
    return bool(((settings.get("reference") or {}).get("generations") or {}).get("replay_areas", False))


def history_needs_another_pass(settings: Mapping[str, Any]) -> bool:
    """A run's ``[reference.generations] history_needs_another_pass``; false for a body stored without it."""
    return bool(((settings.get("reference") or {}).get("generations") or {}).get("history_needs_another_pass", False))


def injected_at_second_pass(settings: Mapping[str, Any]) -> bool:
    """A run's ``[reference.generations] injected_at_second_pass``; false for a body stored without it."""
    return bool(((settings.get("reference") or {}).get("generations") or {}).get("injected_at_second_pass", False))


def step_end(first: float, step: float, mjdobs: float) -> float:
    """The end of the step that holds a frame taken at ``mjdobs``: the steps are consecutive spans of ``step``
    days from ``first``, each holding its start and not its end."""
    n = math.floor((mjdobs - first) / step) + 1
    while first + n * step <= mjdobs:           # the division rounded down across a boundary
        n += 1
    return first + n * step


def connected(groups: Iterable[Iterable[int]]) -> dict[int, int]:
    """The areas that ``groups`` of tiles make, two tiles being in one when a group holds both, and so on through
    the others: each tile to the lowest tile of its area."""
    above: dict[int, int] = {}

    def area(tile: int) -> int:
        while above.setdefault(tile, tile) != tile:
            above[tile] = tile = above[above[tile]]
        return tile
    for group in groups:
        found = {area(tile) for tile in group}
        for other in found:
            above[other] = min(found)
    return {tile: area(tile) for tile in list(above)}


def recorded_clock(scopes: Iterable[Mapping[str, Any]]) -> float | None:
    """Where a run's replay clock stood when it last made a job, from its jobs' ``scopes``; an area's, from those
    of the jobs on its tiles.

    A job planned behind the time now carries the ``clock`` [MJD] it was planned at. A reference or a
    difference made under the rule without one was planned at the time now, which the clock does not leave:
    :data:`PRESENT`. ``None`` when there is no such job.
    """
    clocks = []
    for scope in scopes:
        if "clock" in scope:
            clocks.append(float(scope["clock"]))
        elif "generation" in scope or "purpose" in scope:
            return PRESENT
    return max(clocks, default=None)


def generation_scope(n: int, passes: Iterable[PassId]) -> dict:
    """What a generation's reference job adds to its scope: its ``generation``, n, and its allowed ``passes``."""
    return {"generation": n, "passes": sorted(list(p) for p in passes)}


def scope_generation(scope: Mapping[str, Any]) -> tuple[int, frozenset[PassId]] | None:
    """:func:`generation_scope` read back: n and the allowed passes; ``None`` for a reference built as no generation."""
    if "generation" not in scope:
        return None
    return int(scope["generation"]), frozenset((int(a), int(b), int(c)) for a, b, c in scope["passes"])


def difference_scope(purpose: str, n: int) -> dict:
    """What a difference job's scope adds under the rule: its ``purpose`` and its reference's ``generation``, n."""
    return {"purpose": purpose, "generation": n}


def scope_difference(scope: Mapping[str, Any], reference: int) -> Difference | None:
    """:func:`difference_scope` read back, with the ``reference`` job the difference was given; ``None`` for a
    difference made under no rule."""
    if "purpose" not in scope:
        return None
    return Difference((int(scope["expid"]), int(scope["sca"]), int(scope["fid"])), scope["purpose"],
                      int(scope["generation"]), reference)


def passes_on_tile(candidates: Iterable[tuple[L2Key, float]], pass_of: Mapping[L2Key, PassId]) -> list[Pass]:
    """A tile's passes in one filter, in the order they ended.

    The passes that ended before any moment are so always the first of the list, whichever began first.

    Parameters
    ----------
    candidates : iterable of (key, mjdobs)
        The frames the planner may choose the tile's reference from, of one filter.
    pass_of : mapping
        Each frame's pass.

    Returns
    -------
    list of Pass
        Ordered by the newest frame's ``mjdobs``, an exact tie by the pass's id.
    """
    frames: dict[PassId, list[tuple[float, L2Key]]] = {}
    for key, mjdobs in candidates:
        frames.setdefault(pass_of[key], []).append((float(mjdobs), key))
    return sorted((Pass(pid, min(rows)[0], max(rows)[0], frozenset(k for _, k in rows))
                   for pid, rows in frames.items()), key=lambda p: (p.last, p.id))


def official_generation(generations: Iterable[Generation]) -> Generation | None:
    """The generation that is the tile's official reference, if one is."""
    return next((g for g in generations if g.official), None)


def coverage_refusal(n: int, generations: Iterable[Generation], choose: Callable[[int], Choice]) -> str | None:
    """Why generation ``n`` is passed over for coverage, ``None`` when it is not.

    Either the planner's estimate refuses the frames of the first n passes, or the reference stage
    already refused a job given all of them: fewer of the same frames cover no more.
    """
    frames, refusal = choose(n)
    if refusal is not None:
        return refusal
    now = {(expid, sca) for expid, sca, _ in frames}
    for g in generations:
        if g.refused and now <= g.frames:
            return f"reference job {g.job} was refused for its coverage with these frames"
    return None


def due_generation(passes: Sequence[Pass], generations: Collection[Generation], now: float,
                   choose: Callable[[int], Choice]) -> int | None:
    """The generation to build next: the lowest due one above the official one's n.

    Parameters
    ----------
    passes : sequence of Pass
        The tile's passes, as :func:`passes_on_tile` orders them.
    generations : collection of Generation
        The tile's generations so far, those refused for coverage included.
    now : float
        The planner's clock [MJD].
    choose : callable
        The frames the planner's selection takes from the first n passes (:data:`Choice`).

    Returns
    -------
    int or None
        n, whose n-th pass has been quiet for more than :data:`QUIET_DAYS` and which is not passed over
        for coverage (:func:`coverage_refusal`); ``None`` when none is left to build. Whether the tile
        already has a reference job in work, or a failed one that holds it, is the caller's to ask.
    """
    official = official_generation(generations)
    n = 1
    while n <= len(passes) and now - passes[n - 1].last > QUIET_DAYS:
        if (official is None or n > official.n) and coverage_refusal(n, generations, choose) is None:
            return n
        n *= 2
    return None


def earlier_passes(own: PassId, passes: Sequence[Pass]) -> int:
    """How many of a tile's ``passes`` count as earlier than ``own``, one of them: those whose newest frame is at
    least :data:`QUIET_DAYS` before its first."""
    first = next(p.first for p in passes if p.id == own)
    return sum(first - p.last >= QUIET_DAYS for p in passes)


def seen_again(own: Iterable[PassId], passes: Sequence[Pass]) -> bool:
    """Whether a tile has had its second pass: whether an image centred on it, of any of the passes ``own``, has an
    earlier one among the tile's ``passes``."""
    return any(earlier_passes(pid, passes) for pid in own)


def search_of(own: PassId, passes: Sequence[Pass], generations: Collection[Generation],
              choose: Callable[[int], Choice]) -> Search:
    """What an image on the tile is searched against.

    Its earlier passes are those whose newest frame is at least :data:`QUIET_DAYS` before the first
    frame of its own pass; with e of them, it is searched against the generation allowed exactly the
    first n, n the largest power of two not above e, and against no other. It is judged at its own
    time and not the clock's, so the order the work is done in changes nothing.

    Parameters
    ----------
    own : PassId
        The image's pass, one of ``passes``.
    passes, generations, choose
        As :func:`due_generation`'s.

    Returns
    -------
    Search
        Not searched with no earlier pass, when its generation is passed over for coverage, or when
        the tile has gone past n with no generation of exactly those passes (an earlier pass arrived
        after it was built); waiting while its generation is still to be built.
    """
    earlier = earlier_passes(own, passes)
    if not earlier:
        return Search(NOT_SEARCHED, reason=NO_EARLIER_PASS)
    n = 1 << (earlier.bit_length() - 1)
    wanted = frozenset(p.id for p in passes[:n])
    same = [g for g in generations if g.n == n and g.passes == wanted]
    if built := [g.job for g in same if not g.refused]:
        return Search(SEARCH, n, job=max(built))
    official = official_generation(generations)
    gone_past = official is not None and official.n >= n
    # A refused generation the tile has gone past is not built again, whatever frames have come since.
    if (gone_past and same) or coverage_refusal(n, generations, choose) is not None:
        return Search(NOT_SEARCHED, n, reason=SHORT_OF_COVERAGE)
    if gone_past:
        return Search(NOT_SEARCHED, n, reason=NO_SUCH_GENERATION)
    return Search(WAITS, n)


def due_handed(handed: Collection[int], generations: Collection[Generation],
               passed_over: Callable[[int], str | None]) -> int | None:
    """The ``handed`` generation an injected side builds next: the lowest above its official one's n that is not
    ``passed_over``, which says of an n why it cannot be built there; ``None`` when none is left."""
    official = official_generation(generations)
    return next((n for n in sorted(handed) if (official is None or n > official.n) and passed_over(n) is None), None)


def search_handed(twin: Search | None, generations: Collection[Generation],
                  passed_over: Callable[[int], str | None]) -> Search:
    """What an injected image is searched against: its own side's generation of the n its delivered ``twin`` is
    searched against.

    Waiting while that is still to be built, or while the twin waits or is still to be taken in (``None``);
    not searched when the twin is not, when the generation is ``passed_over``, or when the tile has gone past it.
    """
    if twin is None:
        return Search(WAITS)
    if twin.state != SEARCH:
        return twin
    if built := [g.job for g in generations if g.n == twin.n and not g.refused]:
        return Search(SEARCH, twin.n, job=max(built))
    official = official_generation(generations)
    why = passed_over(twin.n) or (NO_SUCH_GENERATION if official is not None and official.n > twin.n else None)
    return Search(NOT_SEARCHED, twin.n, reason=why) if why else Search(WAITS, twin.n)


def tally(searches: Iterable[Search]) -> dict:
    """How many images are searched, waiting for their generation, and not searched by reason."""
    found = {"searched": 0, "waiting": 0, "not_searched": {}}
    for s in searches:
        if s.state == NOT_SEARCHED:
            found["not_searched"][s.reason] = found["not_searched"].get(s.reason, 0) + 1
        else:
            found["searched" if s.state == SEARCH else "waiting"] += 1
    return found


def history_owed(searches: Mapping[L2Key, Search], packets: Collection[L2Key], against: Mapping[L2Key, int],
                 reference: int | None, building: bool, pass_of: Mapping[L2Key, PassId] | None = None,
                 built_from: Collection[PassId] = ()) -> list[L2Key]:
    """The images on a tile owed a history difference against its official reference, in key order.

    Parameters
    ----------
    searches : mapping
        Each image centred on the tile, and what it is searched against (:func:`search_of`).
    packets : collection of L2Key
        The images whose packet set is official.
    against : mapping
        The reference job each image's official difference was made against; no entry for an image with none.
    reference : int or None
        The job of the tile's official reference.
    building : bool
        Whether the tile has a generation due, in work or failed, or may have one due once the files
        still to be taken in are: then none is owed yet.
    pass_of : mapping or None
        Each image's pass, under ``history_needs_another_pass``; ``None`` without it.
    built_from : collection of PassId
        The passes of the frames ``reference`` was built from, read with ``pass_of`` alone.

    Returns
    -------
    list of L2Key
        The settled images, not searched or with their search's packets official, whose official
        difference is not against ``reference``; with ``pass_of``, only those of which ``reference``
        holds a frame of another pass.
    """
    if building or reference is None:
        return []
    return sorted(k for k, s in searches.items()
                  if (s.state == NOT_SEARCHED or k in packets) and against.get(k) != reference
                  and (pass_of is None or any(p != pass_of.get(k) for p in built_from)))
