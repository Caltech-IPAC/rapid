"""RAPID pipeline package.

``rapidpipe`` is the import package of the ``rapid-pipeline`` distribution:
Roman Alerts Promptly from Image Differencing, rebuilt to the foundation
plan (v5, 2026-10-20). It has eight subpackages -- ``stages`` (one module
per stage, each exporting ``run(job)``), ``products`` (identifiers, kinds, manifest types and spatial
derivations), ``db`` (the connection and identifiers), ``science`` (the
algorithms stages call), ``foundation`` (runs, jobs, the publisher and the
official bindings over ``database/schema.sql``), ``launch`` (submitting a
job to Batch or running it locally), ``vpo`` (the duties of regular
operations) and ``cli`` (the command-line tool)
-- and two leaf modules, ``exitcodes`` and
``log``, which import no other part of the package.

Dependency direction is a fixed layer order, and a unit imports only units
strictly below it: the leaves < ``products`` < ``db``, ``science`` and
``foundation`` (which do not import each other) < ``stages`` < ``launch``
< ``vpo`` < ``cli``. Stage modules never import each other. ``tests/unit/test_dependency_direction.py`` enforces all of it.

Importing the package makes the two process-wide settings that keep a
pipeline process from contacting an outside host on a library's own
initiative. They are made here because every way a pipeline process
starts imports this package before any other library can act: the command
line (``rapidpipe job run`` in a Batch container, ``job local``,
``loop``), the catalog store's commands (``python -m
rapidpipe.science.catalogs.store``: ``ingest-ss``, ``sync-crds`` and the
imports), the hand tools run as modules, and a worker forked or a tool
started from any of them.

- astropy's automatic downloads are off
  (``astropy.utils.iers.conf.auto_download``): the pipeline never asks
  astropy to fetch an IERS or leap-second table, and reads the ones
  installed with it.
- onnxruntime's telemetry is off (``ORT_DISABLE_TELEMETRY=1`` in the
  environment, its documented switch, onnxruntime ``docs/Privacy.md``).
  The installed onnxruntime carries Microsoft's 1DS telemetry, on by
  default: from its import it keeps a device identifier and an event store
  under the home directory and uploads to
  ``mobile.events.data.microsoft.com`` from a thread of its own, about ten
  seconds in and again with back-off (traced 2026-12-08, the outside-data
  rows of ``docs/foundation-smdc-step.md``). The variable must be set
  before onnxruntime is first imported, by anything, which is why it is
  here and not where the difference stage creates its session:
  ``onnxruntime.disable_telemetry_events()`` comes after the import has
  queued its first event, and the same trace showed the upload attempts
  unchanged under it.
"""

import os as _os

from astropy.utils import iers as _iers

__version__ = "0.1.0"

_iers.conf.auto_download = False
_os.environ["ORT_DISABLE_TELEMETRY"] = "1"
