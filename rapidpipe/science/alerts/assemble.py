"""Alert assembly and the Avro container, as pure functions over plain records.

- the registry check run at import (``_validate_registry``) and the
  registry-driven builders (``build_record`` and ``build_*``);
- :func:`assemble_alert`: one alert from its source, object, history,
  matches and cutouts. The run's ``reliability`` (threshold and model
  version) is stamped only on a scored trigger (``source.rb`` not null),
  and ``reliabilityScores`` lists every score the trigger has;
- :func:`load_schema`: the reader package's ``schema/<major>/<minor>/*.avsc``,
  checked against the registry first (:func:`schema_problems`);
- :func:`serialize_alert`: one alert as schemaless Avro bytes;
- :class:`AlertContainer`: a fastavro object container (codec deflate at
  level 6, fastavro's default block size), with a caller-given sync marker
  so the bytes are reproducible.

Blocks. fastavro writes a container as a header followed by sync-marked
blocks, packing records into a block until it reaches the sync interval
(16 000 bytes, fastavro's default); a block decodes on its own given the
header. An alert with three 129x129 cutouts (about 90 kB) fills a block
alone; smaller alerts share one unless the caller flushes between them, as
the packet stage does.

Reproducible bytes. Given the same records in the same order, the same
schema, codec, level and sync marker, fastavro writes the same bytes: the
header carries only the schema (key-sorted by :func:`load_schema`, since
fastavro's own key order follows the process's hash seed) and the codec,
deflate is deterministic, and the FITS cutouts carry no date and take their
dither's seed from the pixels. The one clock value in an alert is
``timeProcessedMjd``; the caller gives :func:`assemble_alert` one value for
every alert of the container, so a rerun that reuses it reproduces the
container.

Kafka. A packet job sends its set through
:func:`rapidpipe.foundation.publish_kafka.deliver`; nothing here imports a
Kafka client.

No database access; files only through the paths and handles callers give.
"""

from __future__ import annotations

import dataclasses
import hashlib
import io
import logging
from pathlib import Path
from typing import Any, BinaryIO, Sequence

import fastavro
import fastavro.schema
import rapid_alert_packet
import fastavro.write
from astropy.time import Time

from rapidpipe.science.alerts import gen_schema
from rapidpipe.science.alerts.param_registry import (
    ALERT_PARAMS, DIA_FORCED_SOURCE_PARAMS, DIA_OBJECT_PARAMS, DIA_SOURCE_PARAMS,
    GAIA_MATCH_PARAMS, LVS_MATCH_PARAMS, NED_MATCH_PARAMS, NOT_USED, RECORDS,
    REF_MATCH_PARAMS, RELIABILITY_SCORE_PARAMS, SS_MATCH_PARAMS, VERSION, Param, Status, dia_source_id, is_nullable,
    midpoint_mjd)
from rapidpipe.science.alerts.records import (
    OFFICIAL_SCORER, Cutouts, ForcedPhot, GaiaMatch, LvsMatch, NedMatch, ObjectRecord,
    RefMatch, ReliabilityScore, Source, SSMatch)
from rapidpipe.science.statistics.lightcurve import flux_statistics

logger = logging.getLogger(__name__)

#: The packaged ``.avsc`` files, in the reader package: ``<major>/<minor>/rapid.v<major>_<minor>.<record>.avsc``.
SCHEMA_ROOT = rapid_alert_packet.get_schema_root()

#: The alert schema version produced.
SCHEMA_VERSION = VERSION

#: The container's codec, part of the MAST delivery contract. The level is not part of the format
#: (any reader inflates any level): 6 takes 5 % more than 1 off a record of RICE-compressed
#: cutouts, whose FITS headers and padding are what deflates (36,923 to 34,941 bytes mean over 203
#: alerts of the alert topic, 2026-12-04), and 9 no more.
DEFAULT_CODEC = "deflate"
DEFAULT_COMPRESSION_LEVEL = 6

# Which normalized record each schema record is built from. The top-level
# alert record is not listed because assemble_alert() fills it directly.
BUILDER_DATA_CLASSES = {
    "reliabilityScore": ReliabilityScore,
    "diaSource": Source,
    "diaForcedSource": ForcedPhot,
    "diaObject": ObjectRecord,
    "ssMatch": SSMatch,
    "refMatch": RefMatch,
    "nedMatch": NedMatch,
    "lvsMatch": LvsMatch,
    "gaiaMatch": GaiaMatch,
}

# Every match record must open with this envelope after its leading
# identifier -- a string (names) or a long (Gaia source_id). Enforced by
# _validate_registry().
MATCH_ENVELOPE = ("ra", "dec", "sep", "pa")
MATCH_ID_TYPES = ("string", "long")


# ---------------------------------------------------------------------------
# Registry validation -- runs at import
# ---------------------------------------------------------------------------

def _available_attributes(data_cls: type) -> set[str]:
    field_names = {f.name for f in dataclasses.fields(data_cls)}
    property_names = {name for name, value in vars(data_cls).items()
                      if isinstance(value, property)}
    return field_names | property_names


def _validate_registry() -> None:
    """Check every IMPLEMENTED param against its builder data class."""
    problems = []
    for record in RECORDS:
        if record.name == "alert":
            continue  # filled directly by assemble_alert(), checked there
        data_cls = BUILDER_DATA_CLASSES.get(record.name)
        for p in record.params:
            if p.status is not Status.IMPLEMENTED:
                continue  # stubs are inactive; nothing to check
            if data_cls is None:
                problems.append(
                    f"{record.name}.{p.name} is IMPLEMENTED, but the "
                    f"{record.name} record has no builder data class")
            elif p.getter is None and (p.attr or p.name) not in _available_attributes(data_cls):
                problems.append(
                    f"{record.name}.{p.name} reads {data_cls.__name__}."
                    f"{p.attr or p.name}, which does not exist")
        if record.name.endswith("Match"):
            names = tuple(p.name for p in record.params)
            if (len(names) < 5 or names[1:5] != MATCH_ENVELOPE
                    or record.params[0].avro not in MATCH_ID_TYPES):
                problems.append(
                    f"{record.name} must open with the match-record "
                    f"envelope: a {' or '.join(MATCH_ID_TYPES)} identifier, then "
                    f"{'/'.join(MATCH_ENVELOPE)} (got {names[:5]})")
    if problems:
        raise ValueError("param_registry.py is inconsistent:\n  "
                         + "\n  ".join(problems))


_validate_registry()


# ---------------------------------------------------------------------------
# Record builders (registry-driven)
# ---------------------------------------------------------------------------

def build_record(param_list: Sequence[Param], data: Any) -> dict[str, Any]:
    """Build a schema-conforming dict, enforcing each param's status."""
    out = {}
    for p in param_list:
        if p.status is Status.NOT_USED:
            continue
        if p.status is not Status.IMPLEMENTED:
            out[p.name] = None  # stubs stay null even if attr/getter is staged
            continue
        try:
            if p.getter is not None:
                value = p.getter(data)
            else:
                value = getattr(data, p.attr or p.name)
        except Exception as exc:
            raise RuntimeError(
                f"getting param {p.name!r} from {type(data).__name__} "
                f"failed: {exc}") from exc
        if value is None and not is_nullable(p.avro):
            raise ValueError(
                f"param {p.name!r} is IMPLEMENTED and non-nullable but its "
                f"value is None (was the {type(data).__name__} populated by "
                f"the packet stage?)")
        out[p.name] = value
    return out


def build_reliability_score(score: ReliabilityScore) -> dict[str, Any]:
    return build_record(RELIABILITY_SCORE_PARAMS, score)


def build_dia_source(source: Source) -> dict[str, Any]:
    return build_record(DIA_SOURCE_PARAMS, source)


def build_dia_object(obj: ObjectRecord) -> dict[str, Any]:
    return build_record(DIA_OBJECT_PARAMS, obj)


def build_dia_forced_source(forced_phot: ForcedPhot) -> dict[str, Any]:
    return build_record(DIA_FORCED_SOURCE_PARAMS, forced_phot)


def build_ss_match(match: SSMatch) -> dict[str, Any]:
    return build_record(SS_MATCH_PARAMS, match)


def build_ref_match(match: RefMatch) -> dict[str, Any]:
    return build_record(REF_MATCH_PARAMS, match)


def build_ned_match(match: NedMatch) -> dict[str, Any]:
    return build_record(NED_MATCH_PARAMS, match)


def build_lvs_match(match: LvsMatch) -> dict[str, Any]:
    return build_record(LVS_MATCH_PARAMS, match)


def build_gaia_match(match: GaiaMatch) -> dict[str, Any]:
    return build_record(GAIA_MATCH_PARAMS, match)


# ---------------------------------------------------------------------------
# Alert assembly
# ---------------------------------------------------------------------------

def assemble_alert(source: Source, obj: ObjectRecord, prv: list[Source], *,
                   ss_matches: list[SSMatch] | None,
                   ref_matches: tuple[list[RefMatch], list[RefMatch]] | None,
                   ned_matches: list[NedMatch] | None,
                   cutouts: Cutouts,
                   lvs_matches: list[LvsMatch] | None = None,
                   gaia_matches: list[GaiaMatch] | None = None,
                   forced: list[ForcedPhot] | None = None,
                   time_proc: float | None = None,
                   reliability: tuple[float | None, str | None] = (None, None),
                   scores: Sequence[ReliabilityScore] = (),
                   detections: list[Source] | None = None,
                   pipeline_version: str,
                   injection_version: str | None) -> dict[str, Any]:
    """One alert, as the dict the schema serializes, from its source, object, history and matches.

    ``ss_matches`` come from :func:`~rapidpipe.science.alerts.crossmatch.match_ss_predictions`,
    and ``source.is_ss_candidate``, which the diaSource record reads, from
    :func:`~rapidpipe.science.alerts.crossmatch.ss_candidate`.
    ``time_proc`` defaults to now. Each match list is None when that
    cross-match did not run. ``reliability`` is the run's ``(rb_threshold,
    rb_version)``, stamped on the trigger when it was scored; prior
    detections keep both null. ``scores`` are the trigger's by the scorers
    the run names beside that one; ``reliabilityScores`` is the official score,
    when there is one, then these, and null when there is none at all and on
    prior detections.

    ``detections`` is every detection of the object up to and including
    the trigger, the set ``nDiaSources`` counts, over which the diaObject's
    first and last detection times and per-filter flux statistics are
    computed; it defaults to the trigger and ``prv``, the same set when
    the history is within the window.

    ``pipeline_version`` is the set's, given by the packet stage (its
    ``pipeline_version``); required, as the field is never null.
    ``injection_version`` is ``datasets.injected`` of the set's dataset, the
    synthetic catalogue's version, None for an image as delivered; required,
    so that no caller calls an injected image delivered by leaving it out.
    """
    source.aid = obj.aid
    if time_proc is None:
        time_proc = float(Time.now().mjd)  # pyright: ignore[reportArgumentType]
    source.time_proc = float(time_proc)
    if source.rb is not None:
        source.rb_threshold, source.rb_version = reliability
        scores = [ReliabilityScore(OFFICIAL_SCORER, source.rb_version, source.rb, source.rb_threshold), *scores]
    source.scores = [build_reliability_score(s) for s in scores] or None

    # Empty, not null, without earlier detections: the history read always runs
    prv_dia_sources = [build_dia_source(p) for p in prv]

    if detections is None:
        detections = [source, *prv]
    # Over every detection nDiaSources counts, not only prv's window, so the
    # first is the object's real first detection.
    # Every time is the exposure's midpoint, as midpointMjd is.
    def mid(d: Source) -> float:
        return midpoint_mjd(d.mjdobs, d.exptime, d.mjdmid)

    mjds = [mid(d) for d in detections]
    obj.first_mjd = min(mjds)
    obj.last_mjd = max(mjds)
    obj.validity_mjd = mid(source)
    obj.flux_stats = flux_statistics((d.band, mid(d), d.fluxfit, d.fluxerr, d.isdiffpos)
                                     for d in detections)
    dia_object = build_dia_object(obj)

    prv_dia_forced_sources = ([build_dia_forced_source(fp) for fp in forced]
                              if forced else None)

    ref_star_matches = ref_galaxy_matches = None
    if ref_matches is not None:
        stars, galaxies = ref_matches
        ref_star_matches = [build_ref_match(m) for m in stars]
        ref_galaxy_matches = [build_ref_match(m) for m in galaxies]

    alert = {
        "schemaVersion": VERSION,
        "pipelineVersion": pipeline_version,
        "timeProcessedMjd": float(time_proc),
        "injectionVersion": injection_version,
        "diaSourceId": dia_source_id(source.source_job, source.sid),
        "diaSource": build_dia_source(source),
        "prvDiaSources": prv_dia_sources,
        "diaObject": dia_object,
        "prvDiaForcedSources": prv_dia_forced_sources,
        "ssMatches": (None if ss_matches is None
                      else [build_ss_match(m) for m in ss_matches]),
        "refStarMatches": ref_star_matches,
        "refGalaxyMatches": ref_galaxy_matches,
        "nedMatches": (None if ned_matches is None
                       else [build_ned_match(m) for m in ned_matches]),
        "lvsMatches": (None if lvs_matches is None
                       else [build_lvs_match(m) for m in lvs_matches]),
        "gaiaMatches": (None if gaia_matches is None
                        else [build_gaia_match(m) for m in gaia_matches]),
        "cutoutDifference": cutouts.difference,
        "cutoutScience": cutouts.science,
        "cutoutReference": cutouts.template,
    }

    expected = {p.name for p in ALERT_PARAMS if p.status is not NOT_USED}
    if set(alert) != expected:
        raise RuntimeError(
            "assemble_alert() and ALERT_PARAMS in param_registry.py disagree: "
            f"missing keys {sorted(expected - set(alert))}, "
            f"unexpected keys {sorted(set(alert) - expected)}")
    return alert


# ---------------------------------------------------------------------------
# Schema and serialization
# ---------------------------------------------------------------------------

def schema_paths(version: str = SCHEMA_VERSION, schema_root: str | Path = SCHEMA_ROOT) -> list[Path]:
    """The ``.avsc`` paths for a schema version, in load order."""
    major, minor = version.split(".")
    namespace = f"rapid.v{major}_{minor}"
    schema_dir = Path(schema_root) / major / minor
    return [schema_dir / f"{namespace}.{record.name}.avsc" for record in RECORDS]


def schema_problems(schema_root: str | Path = SCHEMA_ROOT) -> list[str]:
    """Where the packaged ``.avsc`` files and the registry disagree; empty when they agree.

    Each record's file must equal, as parsed JSON, what the generator writes from the registry,
    so a type, doc, order, namespace or version difference is a problem.
    ``python -m rapidpipe.science.alerts.gen_schema --check`` prints the diff.
    """
    return gen_schema.schema_problems(SCHEMA_VERSION, schema_root)


def load_schema(version: str = SCHEMA_VERSION, schema_root: str | Path = SCHEMA_ROOT):
    """The parsed alert schema, checked against the registry for the production version."""
    if version == SCHEMA_VERSION:
        problems = schema_problems(schema_root)
        if problems:
            raise RuntimeError("Avro schema files are out of sync with param_registry.py:\n  "
                               + "\n  ".join(problems))
    paths = [str(p) for p in schema_paths(version, schema_root)]
    return _key_sorted(fastavro.schema.load_schema_ordered(paths))


def _key_sorted(value: Any) -> Any:
    """``value`` with every dict's keys sorted; list order (field order) untouched.

    fastavro's parsed schema orders each field's keys by set iteration, which
    follows the process's string-hash seed, and a container's header embeds
    that schema as JSON text. Sorting the keys makes the header -- and so the
    container bytes -- the same in every process; the schema is unchanged.
    """
    if isinstance(value, dict):
        return {key: _key_sorted(value[key]) for key in sorted(value)}
    if isinstance(value, list):
        return [_key_sorted(item) for item in value]
    return value


def serialize_alert(alert_dict: dict[str, Any], schema: Any = None) -> bytes:
    """Schemaless Avro bytes for one alert."""
    if schema is None:
        schema = load_schema()
    buf = io.BytesIO()
    fastavro.schemaless_writer(buf, schema, alert_dict)
    return buf.getvalue()


def sync_marker_for(seed: str) -> bytes:
    """A 16-byte Avro sync marker derived from ``seed`` (the attempt id), so bytes repeat."""
    return hashlib.sha256(seed.encode()).digest()[:16]


class AlertContainer:
    """One Avro object container of alerts, blocks packed as fastavro packs them.

    :meth:`write` appends one alert and returns its 0-based ordinal in the
    container. :meth:`flush` writes out the open block (call it before
    closing the file).
    """

    def __init__(self, fo: BinaryIO, schema: Any = None, *, codec: str = DEFAULT_CODEC,
                 compression_level: int = DEFAULT_COMPRESSION_LEVEL,
                 sync_marker: bytes | None = None) -> None:
        if schema is None:
            schema = load_schema()
        self._writer = fastavro.write.Writer(fo, schema, codec=codec,
                                             compression_level=compression_level,
                                             sync_marker=sync_marker)
        self.count = 0

    def write(self, alert: dict[str, Any]) -> int:
        self._writer.write(alert)
        self.count += 1
        return self.count - 1

    def flush(self) -> None:
        self._writer.flush()
