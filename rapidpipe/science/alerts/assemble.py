# ported-from: alerts/produce.py, alerts/providers.py @ 82bbca68
"""Alert assembly and the Avro container, ported from `dev`'s ``alerts/produce.py``.

`origin/dev`'s ``alerts/produce.py`` (Emily Everetts, 07/26), as pure
functions over plain records instead of methods over a live provider:

- the registry check run at import (``_validate_registry``) and the
  registry-driven builders (``build_record`` and ``build_*``), unchanged;
- :func:`assemble_alert`: `dev`'s ``assemble_alert_for_source``, given the
  object, history, matches and cutouts the provider used to fetch, and
  `dev`'s stamping of ``rb_threshold`` and ``rb_version`` (883e3876) passed
  in as ``reliability``, stamped only on a scored trigger (``source.rb``
  not null), where `dev` stamps every trigger;
- :func:`load_schema`: the reader package's ``schema/<major>/<minor>/*.avsc``,
  checked against the registry first (:func:`schema_problems`, `dev`'s
  ``gen_schema.schema_problems``);
- :func:`serialize_alert`, unchanged;
- :class:`AlertContainer`: `dev`'s ``open_alert_archive`` (a fastavro
  object container, codec deflate (at level 6, `dev`'s is 1), fastavro's default
  block size), with a caller-given sync marker so the bytes are
  reproducible.

`dev`'s ``batch_produce``, its ``BatchStats`` and the read-back of a closed
container's blocks (``locate_records``) were ported here and had no caller
after the foundation's verbs replaced the run model (2026-10-20): the packet
stage (``rapidpipe/stages/packet.py``) assembles each alert itself. The port
is in this file's history.

Blocks. fastavro writes a container as a header followed by sync-marked
blocks, packing records into a block until it reaches the sync interval
(16 000 bytes, `dev`'s default, kept); a block decodes on its own given the
header. An alert with three 129x129 cutouts (about 90 kB; 251 kB before
00.09 compressed them) fills a block alone; smaller alerts share one.

Reproducible bytes. Given the same records in the same order, the same
schema, codec, level and sync marker, fastavro writes the same bytes: the
header carries only the schema (key-sorted by :func:`load_schema`, since
fastavro's own key order follows the process's hash seed) and the codec,
deflate is deterministic, and the FITS cutouts carry no date and take their dither's seed from the pixels. The one clock value in an alert is
``timeProcessedMjd``; the caller gives :func:`assemble_alert` one value for
every alert of the container (`dev` stamps each alert with its own
``Time.now()``), so a rerun that reuses it reproduces the container.

Kafka. `dev`'s ``publish_alert`` is not ported: a packet job sends its set
through :func:`rapidpipe.foundation.publish_kafka.deliver`, and nothing here
imports a Kafka client.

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
    ALERT_PARAMS, DIA_FORCED_SOURCE_PARAMS, DIA_OBJECT_BAND_STATS_PARAMS, DIA_OBJECT_PARAMS,
    DIA_SOURCE_PARAMS, GAIA_MATCH_PARAMS, LVS_MATCH_PARAMS, NED_MATCH_PARAMS, NOT_USED,
    PSF_FLUX_UNRELIABLE_BITS, RECORDS, REF_MATCH_PARAMS, SS_MATCH_PARAMS, VERSION, Param, Status,
    is_nullable, midpoint_mjd)
from rapidpipe.science.alerts.records import (
    Cutouts, ForcedPhot, GaiaMatch, LvsMatch, NedMatch, ObjectRecord,
    RefMatch, Source, SSMatch)
from rapidpipe.science.statistics.lightcurve import flux_statistics

logger = logging.getLogger(__name__)

#: The packaged ``.avsc`` files, in the reader package: ``<major>/<minor>/rapid.v<major>_<minor>.<record>.avsc``.
SCHEMA_ROOT = rapid_alert_packet.get_schema_root()

#: The alert schema version this port produces (`dev`'s ``param_registry.VERSION``).
SCHEMA_VERSION = VERSION

#: `dev`'s archive codec (``open_alert_archive``): "part of the MAST delivery contract". The level
#: is not part of the format (any reader inflates any level): `dev`'s 1 suited float pixels that
#: do not deflate; 6 takes 5 % more off a record of RICE-compressed cutouts, whose FITS headers
#: and padding are what deflates (36,923 to 34,941 bytes mean over 203 topic alerts, 2026-12-04),
#: and 9 no more.
DEFAULT_CODEC = "deflate"
DEFAULT_COMPRESSION_LEVEL = 6

# Which normalized record each schema record is built from. The top-level
# alert record is not listed because assemble_alert() fills it directly.
BUILDER_DATA_CLASSES = {
    "diaSource": Source,
    "diaForcedSource": ForcedPhot,
    "diaObjectBandStats": tuple,     # a (band, FluxStatistics) pair, read by getters
    "diaObject": ObjectRecord,
    "ssMatch": SSMatch,
    "refMatch": RefMatch,
    "nedMatch": NedMatch,
    "lvsMatch": LvsMatch,
    "gaiaMatch": GaiaMatch,
}

# Every match record opens with this envelope, after the catalogue's
# identifier where it has one a reader can use elsewhere -- a string (names)
# or a long (Gaia source_id); refMatch has none. Enforced by
# _validate_registry().
MATCH_ENVELOPE = ("ra", "dec", "sep")
MATCH_ID_TYPES = ("string", "long")


# ---------------------------------------------------------------------------
# Registry validation -- runs at import, as in dev
# ---------------------------------------------------------------------------

def _available_attributes(data_cls: type) -> set[str]:
    field_names = {f.name for f in dataclasses.fields(data_cls)}
    property_names = {name for name, value in vars(data_cls).items()
                      if isinstance(value, property)}
    return field_names | property_names


def _validate_registry() -> None:
    """Check every IMPLEMENTED param against its builder data class (`dev`, unchanged)."""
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
            n = len(MATCH_ENVELOPE)
            with_id = names[1:n + 1] == MATCH_ENVELOPE and record.params[0].avro in MATCH_ID_TYPES
            if not with_id and names[:n] != MATCH_ENVELOPE:
                problems.append(
                    f"{record.name} must open with the match-record envelope: "
                    f"{'/'.join(MATCH_ENVELOPE)}, after a {' or '.join(MATCH_ID_TYPES)} "
                    f"identifier if it has one (got {names[:n + 1]})")
    if problems:
        raise ValueError("param_registry.py is inconsistent:\n  "
                         + "\n  ".join(problems))


_validate_registry()


# ---------------------------------------------------------------------------
# Record builders (registry-driven, dev unchanged)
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
                f"the provider?)")
        out[p.name] = value
    return out


def build_dia_source(source: Source) -> dict[str, Any]:
    return build_record(DIA_SOURCE_PARAMS, source)


def build_dia_object(obj: ObjectRecord) -> dict[str, Any]:
    record = build_record(DIA_OBJECT_PARAMS, obj)
    record["bandStats"] = [build_record(DIA_OBJECT_BAND_STATS_PARAMS, pair)
                           for pair in record["bandStats"]]
    return record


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
                   pipeline_version: str,
                   dataset: str,
                   forced: list[ForcedPhot] | None = None,
                   time_proc: float | None = None,
                   reliability: tuple[float | None, str | None] = (None, None),
                   detections: list[Source] | None = None) -> dict[str, Any]:
    """`dev`'s ``assemble_alert_for_source``, with the provider's answers passed in.

    ``pipeline_version`` is the revision of the code that made the alert
    and ``dataset`` the scope of its RAPID keys. ``time_proc`` defaults to
    now, as `dev` stamps it. Each match list is None when that cross-match
    did not run, as in `dev`, and ``forced`` likewise: None when forced
    photometry did not run, a list (empty when no image had a fit attempt)
    when it did. ``reliability`` is
    the run's ``(rb_threshold, rb_version)``, stamped on the trigger when it
    was scored; prior detections keep both null, as in `dev`.

    ``detections`` is every detection of the object up to and including
    the trigger, the set ``nDiaSources`` counts, over which the diaObject's
    first detection and per-band flux statistics are computed (rebuild, not
    `dev`: `dev` ships them null); it defaults to the trigger and ``prv``,
    the same set when the history is within the window. A band's statistics
    count the detections with a flux and none of
    ``PSF_FLUX_UNRELIABLE_BITS``, each at its exposure midpoint.
    """
    source.aid = obj.aid
    if time_proc is None:
        time_proc = float(Time.now().mjd)  # pyright: ignore[reportArgumentType]
    if source.rb is not None:
        source.rb_threshold, source.rb_version = reliability

    if detections is None:
        detections = [source, *prv]
    midpoint = {id(d): midpoint_mjd(d.mjdobs, d.exptime, d.mjdmid) for d in detections}
    obj.first_mjd = min(midpoint.values())
    obj.flux_stats = flux_statistics(
        (d.band, midpoint[id(d)], d.fluxfit, d.fluxerr, d.isdiffpos) for d in detections
        if d.fluxfit is not None and not (d.flags or 0) & PSF_FLUX_UNRELIABLE_BITS)
    dia_object = build_dia_object(obj)

    prv_dia_forced_sources = (None if forced is None
                              else [build_dia_forced_source(fp) for fp in forced])

    ref_star_matches = ref_galaxy_matches = None
    if ref_matches is not None:
        stars, galaxies = ref_matches
        ref_star_matches = [build_ref_match(m) for m in stars]
        ref_galaxy_matches = [build_ref_match(m) for m in galaxies]

    alert = {
        "schemaVersion": VERSION,
        "pipelineVersion": pipeline_version,
        "dataset": dataset,
        "timeProcessedMjd": float(time_proc),
        "diaSource": build_dia_source(source),
        "diaObject": dia_object,
        "prvDiaSources": [build_dia_source(p) for p in prv],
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
    """The ``.avsc`` paths for a schema version, in load order (`dev`, unchanged)."""
    major, minor = version.split(".")
    namespace = f"rapid.v{major}_{minor}"
    schema_dir = Path(schema_root) / major / minor
    return [schema_dir / f"{namespace}.{record.name}.avsc" for record in RECORDS]


def schema_problems(schema_root: str | Path = SCHEMA_ROOT) -> list[str]:
    """Where the packaged ``.avsc`` files and the registry disagree; empty when they agree.

    `dev`'s comparison (``gen_schema.schema_problems``): each record's file
    must equal, as parsed JSON, what the generator writes from the registry,
    so a type, doc, order, namespace or version difference is a problem.
    ``python -m rapidpipe.science.alerts.gen_schema --check`` prints the diff.
    """
    return gen_schema.schema_problems(SCHEMA_VERSION, schema_root)


def load_schema(version: str = SCHEMA_VERSION, schema_root: str | Path = SCHEMA_ROOT):
    """The parsed alert schema, checked against the registry for the production version.

    An earlier version is loaded from its own ``alert`` file, as the reader
    package does: its records are its directory's, not the registry's (00.10
    added ``diaObjectBandStats``, which no earlier directory holds).
    """
    if version != SCHEMA_VERSION:
        path = rapid_alert_packet.get_schema_path(version, schema_root)
        return _key_sorted(fastavro.schema.load_schema(str(path)))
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
    """Schemaless Avro bytes for one alert, as `dev` counts and would publish them."""
    if schema is None:
        schema = load_schema()
    buf = io.BytesIO()
    fastavro.schemaless_writer(buf, schema, alert_dict)
    return buf.getvalue()


def sync_marker_for(seed: str) -> bytes:
    """A 16-byte Avro sync marker derived from ``seed`` (the attempt id), so bytes repeat."""
    return hashlib.sha256(seed.encode()).digest()[:16]


class AlertContainer:
    """`dev`'s ``open_alert_archive``: one Avro object container, `dev`'s block packing.

    :meth:`write` appends one alert and returns its 0-based ordinal in the
    container. :meth:`flush` writes out the last block (call it before
    closing the file; `dev` flushes on exit, also after an error).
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
