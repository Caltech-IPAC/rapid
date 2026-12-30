"""The packet stage's science: the alert's contents and its Avro form, as pure functions.

The stage reads the rows and files and passes plain records in; nothing
here queries a database.

- ``param_registry``: the schema's parameter registry.
- ``gen_schema``: the ``.avsc`` files written from the registry.
- ``records``: the normalized records (Source, ObjectRecord, ...).
- ``cutouts``: stamp extraction, on ``astropy.io.fits``.
- ``crossmatch``: solar-system, reference-catalog, NED, NED-LVS and Gaia matching.
- ``kona``: the known solar-system objects predicted on a chip.
- ``forced``: forced PSF and aperture photometry at fixed positions.
- ``calibration``: fluxes to nJy.
- ``assemble``: builders, alert assembly, the Avro container.

The schema files are package data of ``rapid_alert_packet``, the reader
package. ``fastavro`` is imported at module scope here (the pipeline image's
conda environment carries it); nothing outside this subpackage and the packet
stage imports it. This subpackage imports nothing from ``rapidpipe.stages``,
``launch`` or ``cli``, and does no database I/O.
"""
