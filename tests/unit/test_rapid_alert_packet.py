"""The reader package, as a consumer outside the pipeline uses it.

Contracts: it imports nothing of the pipeline; every packaged schema
version is found by its id (major * 100 + minor) and by its version; a
Kafka message value is five bytes, a zero and the schema id big-endian,
then the record, and reads back under the schema its id names; a value
that does not begin with the zero is refused; a value naming a schema the
registry lacks is refused with the version and, when it is newer, the
advice to upgrade; a container file of alerts
reads under the schema it carries; a cutout reads whether its image is in
the primary HDU (before 00.09) or a compressed extension.
"""

from __future__ import annotations

import ast
import io
from pathlib import Path

import fastavro
import numpy as np
import pytest
import rapid_alert_packet
from astropy.io import fits

from rapidpipe.science.alerts.param_registry import VERSION

ONE = fastavro.parse_schema({"type": "record", "name": "P", "fields": [{"name": "sid", "type": "long"}]})


def test_the_package_imports_nothing_of_the_pipeline():
    for path in Path(rapid_alert_packet.__file__).parent.glob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            names = ([a.name for a in node.names] if isinstance(node, ast.Import)
                     else [node.module or ""] if isinstance(node, ast.ImportFrom) and not node.level else [])
            assert not [n for n in names if n.split(".")[0] in ("rapidpipe", "modules", "database")], path.name


def test_every_packaged_version_is_found_by_id_and_by_version():
    registry = rapid_alert_packet.SchemaRegistry.from_filesystem()
    assert rapid_alert_packet.schema_id("00.09") == 9 and rapid_alert_packet.schema_id("01.02") == 102
    assert rapid_alert_packet.get_latest_schema_version() == VERSION in registry.known_versions
    for version in registry.known_versions:
        schema = registry.get_by_version(version)
        assert schema is registry.get_by_id(schema.get_schema_id())
        assert schema.definition["name"] == f"rapid.v{version.replace('.', '_')}.alert"


def test_a_message_value_is_the_wire_header_and_the_record_and_reads_back():
    registry = rapid_alert_packet.SchemaRegistry()
    registry.register_schema(rapid_alert_packet.Schema(ONE, "01.02"))
    value = rapid_alert_packet.serialize_alert({"sid": 7}, registry.get_by_id(102))
    assert value == b"\x00\x00\x00\x00\x66" + b"\x0e"          # zero, id 102 big-endian, then Avro's 7
    assert rapid_alert_packet.deserialize_alert(value, registry) == {"sid": 7}
    with pytest.raises(ValueError, match="first byte"):
        rapid_alert_packet.deserialize_alert(b"Obj\x01" + value, registry)


def test_a_message_of_a_schema_the_registry_lacks_says_which_and_what_to_do():
    registry = rapid_alert_packet.SchemaRegistry()
    registry.register_schema(rapid_alert_packet.Schema(ONE, "01.02"))
    newer = rapid_alert_packet.wire.header(103) + b"\x0e"
    with pytest.raises(LookupError, match=r"id 103 \(version 01\.03\).*01\.02.*upgrade rapid_alert_packet"):
        rapid_alert_packet.deserialize_alert(newer, registry)
    with pytest.raises(LookupError, match=r"version 00\.05") as raised:
        registry.get_by_version("00.05")
    assert "upgrade" not in str(raised.value)


def test_a_container_file_reads_under_the_schema_it_carries():
    schema = rapid_alert_packet.Schema(ONE, "01.02")
    assert schema.validate({"sid": 1}) and not schema.validate({"sid": "x"})
    stream = io.BytesIO()
    schema.store_alerts(stream, [{"sid": 1}, {"sid": 2}])
    stream.seek(0)
    assert list(schema.retrieve_alerts(stream)) == [{"sid": 1}, {"sid": 2}]


def test_a_cutout_reads_from_the_primary_hdu_or_a_compressed_extension():
    pixels = np.random.default_rng(3).normal(0.0, 1.0, (129, 129)).astype(np.float32)
    plain, packed = io.BytesIO(), io.BytesIO()
    fits.PrimaryHDU(pixels).writeto(plain)
    fits.HDUList([fits.PrimaryHDU(), fits.CompImageHDU(pixels, compression_type="RICE_1",
                                                         quantize_level=4)]).writeto(packed)
    assert np.array_equal(rapid_alert_packet.read_cutout(plain.getvalue())[0], pixels)
    data, header = rapid_alert_packet.read_cutout(packed.getvalue())
    assert data.shape == (129, 129) and np.abs(data - pixels).max() < 0.5 and header["NAXIS1"] == 129
    with pytest.raises(ValueError):
        empty = io.BytesIO()
        fits.PrimaryHDU().writeto(empty)
        rapid_alert_packet.read_cutout(empty.getvalue())
