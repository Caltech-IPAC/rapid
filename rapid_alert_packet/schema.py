"""The alert schemas this package ships, and the registry that finds one by its id.

An alert schema is a set of Avro record definitions, one ``.avsc`` file
per record: the top-level ``alert`` record and the records it holds
(``diaSource``, ``diaObject``, ``diaForcedSource`` and one per kind of
catalogue match). Every field's meaning and unit is in its ``doc`` string
in those files. They are laid out as Rubin's are::

    schema/<major>/<minor>/rapid.v<major>_<minor>.<record>.avsc

Every version ever sent is kept, so an old alert stays readable.

A version is written ``"00.09"``. Its id is ``major * 100 + minor``, so
``"00.09"`` is 9 and ``"01.02"`` is 102 (Rubin's rule). That integer is
what a Kafka message carries to say which schema reads it
(:mod:`rapid_alert_packet.wire`).
"""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any, BinaryIO, Iterable

import fastavro
import fastavro.schema

__all__ = ["Schema", "SchemaRegistry", "get_latest_schema_version", "get_schema_path",
           "get_schema_root", "schema_id"]


def get_schema_root() -> Path:
    """The directory of schema files this package ships.

    Returns
    -------
    pathlib.Path
        The directory that holds ``<major>/<minor>/*.avsc``.
    """
    return Path(__file__).resolve().parent / "schema"


def schema_id(version: str) -> int:
    """The integer id of a schema version.

    Parameters
    ----------
    version : str
        A version as ``"<major>.<minor>"``, for example ``"00.09"``.

    Returns
    -------
    int
        ``major * 100 + minor``: 9 for ``"00.09"``, 102 for ``"01.02"``.
    """
    major, minor = version.split(".")
    return int(major) * 100 + int(minor)


def _version_of(schema_id: int) -> str:
    """The version an id stands for: 9 is ``"00.09"``."""
    return f"{schema_id // 100:02d}.{schema_id % 100:02d}"


def _versions(root: Path) -> list[str]:
    """Every version with a directory under ``root``, oldest first."""
    return sorted((f"{path.parent.name}.{path.name}" for path in root.glob("*/*") if path.is_dir()),
                  key=schema_id)


def get_latest_schema_version(root: str | Path | None = None) -> str:
    """The newest schema version to hand.

    Parameters
    ----------
    root : str or pathlib.Path, optional
        A directory laid out as :func:`get_schema_root`'s. Default: the
        schemas this package ships.

    Returns
    -------
    str
        The version with the highest id, for example ``"00.09"``.
    """
    return _versions(Path(root) if root else get_schema_root())[-1]


def get_schema_path(version: str, root: str | Path | None = None) -> Path:
    """The file of a version's top-level ``alert`` record.

    The other records of the version are the other files of the same
    directory; loading the ``alert`` file loads them too.

    Parameters
    ----------
    version : str
        A version as ``"<major>.<minor>"``.
    root : str or pathlib.Path, optional
        A directory laid out as :func:`get_schema_root`'s. Default: the
        schemas this package ships.

    Returns
    -------
    pathlib.Path
        ``<root>/<major>/<minor>/rapid.v<major>_<minor>.alert.avsc``.
    """
    major, minor = version.split(".")
    return (Path(root) if root else get_schema_root()) / major / minor / f"rapid.v{major}_{minor}.alert.avsc"


class Schema:
    """One version of the alert schema.

    Most readers never make one: :func:`rapid_alert_packet.deserialize_alert`
    finds the right version for each message. Make one to read or write
    alerts of a version you choose, or to check a record against it.

    Parameters
    ----------
    definition : dict
        The parsed Avro schema of the ``alert`` record, as
        ``fastavro.schema.load_schema`` returns it.
    version : str
        The version it is, as ``"<major>.<minor>"``.

    Attributes
    ----------
    definition : dict
        The parsed Avro schema.
    version : str
        The schema's version.

    Examples
    --------
    >>> schema = Schema.from_file()            # the newest version shipped
    >>> schema.version
    '00.09'
    >>> schema.get_schema_id()
    9
    """

    def __init__(self, definition: Any, version: str) -> None:
        self.definition = definition
        self.version = version

    @classmethod
    def from_file(cls, filename: str | Path | None = None) -> "Schema":
        """Load a schema version from its files.

        Parameters
        ----------
        filename : str or pathlib.Path, optional
            The version's ``alert`` record file (:func:`get_schema_path`);
            the version is read from its two parent directories. Default:
            the newest version this package ships.

        Returns
        -------
        Schema
        """
        path = Path(filename) if filename else get_schema_path(get_latest_schema_version())
        return cls(fastavro.schema.load_schema(str(path)), f"{path.parent.parent.name}.{path.parent.name}")

    def get_schema_id(self) -> int:
        """This version's integer id (:func:`schema_id`), the one a Kafka message carries."""
        return schema_id(self.version)

    def serialize(self, record: dict) -> bytes:
        """Write one alert as Avro, without the schema.

        These are the bytes that follow the five-byte header in a Kafka
        message (:func:`rapid_alert_packet.serialize_alert` adds the header).

        Parameters
        ----------
        record : dict
            An alert, as :meth:`deserialize` returns one.

        Returns
        -------
        bytes
        """
        out = io.BytesIO()
        fastavro.schemaless_writer(out, self.definition, record)
        return out.getvalue()

    def deserialize(self, record: bytes) -> dict:
        """Read one alert from the bytes :meth:`serialize` wrote.

        The bytes do not say which schema wrote them, so they must be read
        with the version that did.

        Parameters
        ----------
        record : bytes
            One alert as Avro, without a schema or a message header.

        Returns
        -------
        dict
            The alert: field name to value, nested records as dicts, arrays
            as lists, the cutouts as bytes
            (:func:`rapid_alert_packet.read_cutout` opens one).
        """
        return fastavro.schemaless_reader(io.BytesIO(record), self.definition)

    def validate(self, record: dict) -> bool:
        """Whether an alert conforms to this version: every field present and of its type.

        Parameters
        ----------
        record : dict
            An alert.

        Returns
        -------
        bool
        """
        return fastavro.validate(record, self.definition, raise_errors=False)

    def store_alerts(self, fp: BinaryIO, records: Iterable[dict]) -> None:
        """Write alerts to an Avro container file.

        A container file carries its schema, so it is read back without
        this package's schema files (:meth:`retrieve_alerts`).

        Parameters
        ----------
        fp : binary file
            Open for writing.
        records : iterable of dict
            The alerts, each conforming to this version.
        """
        fastavro.writer(fp, self.definition, records, codec="deflate")

    @staticmethod
    def retrieve_alerts(fp: BinaryIO) -> Iterable[dict]:
        """Read the alerts of an Avro container file, under the schema the file carries.

        Parameters
        ----------
        fp : binary file
            Open for reading, at the start of the file.

        Returns
        -------
        iterable of dict
            The alerts, read one at a time as the iterable is consumed; its
            ``writer_schema`` attribute is the schema the file carries.
        """
        return fastavro.reader(fp)


class SchemaRegistry:
    """The schema versions to hand, found by id or by version.

    There is no registry service to contact: the schema files are the
    registry. :meth:`from_filesystem` loads every version this package
    ships, which is what reading the stream needs.

    Examples
    --------
    >>> registry = SchemaRegistry.from_filesystem()
    >>> sorted(registry.known_versions)
    ['00.06', '00.07', '00.08', '00.09']
    >>> registry.get_by_id(9).version
    '00.09'
    """

    def __init__(self) -> None:
        self._by_id: dict[int, Schema] = {}

    @classmethod
    def from_filesystem(cls, root: str | Path | None = None) -> "SchemaRegistry":
        """Load every schema version under a directory.

        Parameters
        ----------
        root : str or pathlib.Path, optional
            A directory laid out as :func:`get_schema_root`'s. Default: the
            schemas this package ships.

        Returns
        -------
        SchemaRegistry
        """
        root = Path(root) if root else get_schema_root()
        registry = cls()
        for version in _versions(root):
            registry.register_schema(Schema.from_file(get_schema_path(version, root)))
        return registry

    def register_schema(self, schema: Schema) -> int:
        """Add a schema version, replacing one of the same id.

        Returns
        -------
        int
            The schema's id.
        """
        self._by_id[schema.get_schema_id()] = schema
        return schema.get_schema_id()

    def get_by_id(self, schema_id: int) -> Schema:
        """The schema version with an id, as a Kafka message names it.

        Parameters
        ----------
        schema_id : int
            A schema id (:func:`schema_id`).

        Returns
        -------
        Schema

        Raises
        ------
        LookupError
            If no version to hand has that id. For an id above the newest
            one known, the stream has moved to a schema version newer than
            the installed package: upgrade ``rapid_alert_packet``.
        """
        try:
            return self._by_id[schema_id]
        except KeyError:
            known = ", ".join(sorted(self.known_versions)) or "none"
            newer = (": the stream is newer than this package, upgrade rapid_alert_packet"
                     if self._by_id and schema_id > max(self._by_id) else "")
            raise LookupError(f"no schema with id {schema_id} (version {_version_of(schema_id)});"
                              f" the versions to hand are {known}{newer}") from None

    def get_by_version(self, version: str) -> Schema:
        """The schema version written ``"<major>.<minor>"``; raises as :meth:`get_by_id` does."""
        return self.get_by_id(schema_id(version))

    @property
    def known_ids(self) -> set[int]:
        """The ids of the versions to hand."""
        return set(self._by_id)

    @property
    def known_versions(self) -> set[str]:
        """The versions to hand, each as ``"<major>.<minor>"``."""
        return {schema.version for schema in self._by_id.values()}
