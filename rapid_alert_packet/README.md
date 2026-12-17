# rapid_alert_packet

Read RAPID alert packets outside the pipeline. The package is modelled on
Rubin's [`lsst.alert.packet`](https://github.com/lsst/alert_packet): the
same class names, the same message framing, the same layout of schema
files, so code written for one stream carries over to the other.

    pip install "git+https://github.com/Caltech-IPAC/rapid#subdirectory=rapid_alert_packet"

It needs `fastavro`, `astropy` and `numpy`.

## One Kafka message

```python
from rapid_alert_packet import deserialize_alert, read_cutout

alert = deserialize_alert(message.value())
print(alert["diaSource"]["ra"], alert["diaSource"]["dec"], alert["diaSource"]["psfFlux"])
pixels, header = read_cutout(alert["cutoutDifference"])    # numpy array, FITS header with WCS
```

## Following the stream

Access is on request. You send the address your client connects from,
and you are sent one small file, `rapid.properties`, which holds the
stream's address, a username and password that are yours alone and your
consumer group, with the names of the topics, which every consumer
shares. The file is a Kafka client properties file, so any client built
on librdkafka reads its settings as they are:

```
bootstrap.servers=...
security.protocol=SASL_SSL
sasl.mechanism=...
sasl.username=...
sasl.password=...
group.id=...
```

The consumer group is the name under which Kafka remembers how far you
have read, so a client that stops and starts again carries on where it
left off. Clients that share a group share the alerts out between them,
each alert going to one of them, so run two clients under one group to
split the work. Your groups are yours alone: you may use any group name
that begins with your username and a hyphen, and no other. The file sets
one, `<username>-main`.

To read the stream again you do not need another group: rewind the one
you have, by seeking your client to the beginning. In `confluent-kafka`
that is an `on_assign` callback given to `subscribe` (below); in
`kafka-python` it is `consumer.seek_to_beginning()`. A second group, such
as `<username>-test`, is for a second reader that keeps its own place.

Keep it readable by you only (`chmod 600 rapid.properties`) and out of
version control. To check the connection before writing any code, with
[`kcat`](https://github.com/edenhill/kcat):

    kcat -F rapid.properties -G "$(grep '^group.id=' rapid.properties | cut -d= -f2)" <topic>

Then, with `confluent-kafka`:

```python
from confluent_kafka import Consumer
from rapid_alert_packet import deserialize_alert, read_cutout

with open("rapid.properties") as lines:
    config = dict(line.strip().split("=", 1) for line in lines if "=" in line and not line.startswith("#"))
config["auto.offset.reset"] = "earliest"     # a group with no place yet starts from the oldest alert kept

consumer = Consumer(config)
consumer.subscribe(["<topic>"])
# To read again from the start, under the same group:
#     def rewind(consumer, partitions):
#         for partition in partitions:
#             partition.offset = OFFSET_BEGINNING      # from confluent_kafka import OFFSET_BEGINNING
#         consumer.assign(partitions)
#     consumer.subscribe(["<topic>"], on_assign=rewind)
try:
    while True:
        message = consumer.poll(10.0)
        if message is None or message.error():
            continue
        alert = deserialize_alert(message.value())
        source = alert["diaSource"]
        print(alert["diaSourceId"], source["midpointMjd"], source["band"], source["psfFlux"])
        if alert["cutoutDifference"] is not None:
            pixels, header = read_cutout(alert["cutoutDifference"])
finally:
    consumer.close()
```

`deserialize_alert` raises `LookupError` when a message names a schema
version newer than the installed package knows; upgrading the package
brings the new schema files. It raises `ValueError` for a value that is
not an alert in this format.

A message's value is the Confluent wire format, as Rubin's is: one zero
byte, the schema's id as a four-byte big-endian integer, then the alert as
Avro without its schema. The id is the schema version, major times 100
plus minor, so version `00.09` is id 9. `deserialize_alert` finds the
schema by that id among the files in `schema/`; there is no registry
service to contact. Kafka compresses the producer's batches (zstd; gzip
before 2026-12-11) and your client undoes that before you see the value.
`confluent-kafka` and the Java client read both as installed; `kafka-python`
needs the `zstandard` package, and reads slowly without `crc32c`.

## A file of alerts

An Avro container file carries its schema, so it reads on its own:

```python
from rapid_alert_packet import Schema

with open("alerts.avro", "rb") as fp:
    for alert in Schema.retrieve_alerts(fp):
        ...
```

## The schemas

`schema/<major>/<minor>/rapid.v<major>_<minor>.<record>.avsc`, one file per
record, every version ever sent. The field descriptions are in the files;
the pipeline writes them from one registry
(`rapidpipe/science/alerts/param_registry.py`) and they are never edited by
hand. `SchemaRegistry.from_filesystem()` loads them all;
`Schema.from_file()` gives the newest.

## Cutouts

`cutoutDifference`, `cutoutScience` and `cutoutReference` are FITS files,
129 pixels square, centred on the detection, each with the parent image's
WCS. Since schema 00.09 the image is RICE-compressed as `fpack` does it
(an empty primary HDU, the image in the first extension), quantized to a
quarter of the cutout's background noise; astropy, CFITSIO, `funpack` and
DS9 read it as an ordinary image. `read_cutout` returns the pixels and
header of a cutout of any version.
