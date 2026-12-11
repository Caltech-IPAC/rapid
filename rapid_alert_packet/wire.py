"""One alert as one Kafka message, in the Confluent wire format, as Rubin's alerts are sent.

A message's value is laid out as::

    byte 0       0, the wire format's own version
    bytes 1-4    the schema's id, a big-endian 32-bit integer
    bytes 5-     the alert as Avro, without its schema

The id says which schema version wrote the alert
(:func:`rapid_alert_packet.schema_id`: version ``00.09`` is id 9). The
reader finds that version among the schema files this package ships, so
there is no registry service to ask, and a reader can follow the stream
across a schema change without being told of it.

The value is not compressed. Kafka compresses the producer's batches
(zstd; gzip before 2026-12-11), and every Kafka client undoes that before
handing over the value.

Each message also has two Kafka headers, ``rapid-set`` and ``rapid-sid``,
which identify the alert inside the pipeline; a reader may ignore them.
"""

from __future__ import annotations

import functools
import struct

from .schema import Schema, SchemaRegistry

__all__ = ["deserialize_alert", "serialize_alert"]

_HEADER = struct.Struct(">bi")   # the wire format's version, 0, and the schema id


def header(schema_id: int) -> bytes:
    """The five bytes that precede an alert of the schema with id ``schema_id``."""
    return _HEADER.pack(0, schema_id)


@functools.cache
def _packaged() -> SchemaRegistry:
    """Every schema version this package ships, loaded once."""
    return SchemaRegistry.from_filesystem()


def serialize_alert(alert: dict, schema: Schema) -> bytes:
    """Make a Kafka message value from an alert.

    Parameters
    ----------
    alert : dict
        An alert conforming to ``schema``.
    schema : Schema
        The schema version to write it under.

    Returns
    -------
    bytes
        The five-byte header naming ``schema``, then the alert as Avro.
    """
    return header(schema.get_schema_id()) + schema.serialize(alert)


def deserialize_alert(value: bytes, registry: SchemaRegistry | None = None) -> dict:
    """Read the alert of a Kafka message value.

    Parameters
    ----------
    value : bytes
        A message's value, whole (``message.value()`` in confluent-kafka,
        ``message.value`` in kafka-python).
    registry : SchemaRegistry, optional
        Where to find the schema the value names. Default: the versions
        this package ships.

    Returns
    -------
    dict
        The alert: field name to value. ``alert["schemaVersion"]`` is the
        version it was written under; ``alert["diaSource"]`` is the
        detection that triggered it; the three ``cutout`` fields are bytes
        that :func:`rapid_alert_packet.read_cutout` opens.

    Raises
    ------
    ValueError
        If the value does not begin with the wire format's zero byte, so is
        not an alert in this format. (A value sent before December 2026
        begins ``Obj`` and is a whole Avro container file, which
        ``fastavro.reader`` reads on its own.)
    LookupError
        If the value names a schema version the registry does not have,
        which for the default registry means the installed package is
        older than the stream.
    """
    version, schema_id = _HEADER.unpack(value[:_HEADER.size])
    if version != 0:
        raise ValueError(f"not a RAPID alert message: its first byte is {version}, not 0")
    return (registry or _packaged()).get_by_id(schema_id).deserialize(value[_HEADER.size:])
