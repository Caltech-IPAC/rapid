"""Read and write RAPID alert packets: the schemas, the Kafka message framing and the cutouts.

The reader's side of the RAPID alert stream, modelled on Rubin's
``lsst.alert.packet`` so that code written for one reads like code for the
other. It needs fastavro, astropy and numpy, and nothing of the pipeline::

    from rapid_alert_packet import deserialize_alert, read_cutout

    alert = deserialize_alert(message.value())           # one Kafka message
    pixels, header = read_cutout(alert["cutoutDifference"])

An Avro container file of alerts (the archive's form) reads with
``Schema.from_file().retrieve_alerts(fp)``.
"""

from .cutout import read_cutout
from .schema import (Schema, SchemaRegistry, get_latest_schema_version, get_schema_path,
                     get_schema_root, schema_id)
from .wire import deserialize_alert, serialize_alert

__all__ = ["Schema", "SchemaRegistry", "deserialize_alert", "get_latest_schema_version",
           "get_schema_path", "get_schema_root", "read_cutout", "schema_id", "serialize_alert"]
