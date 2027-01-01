"""RAPID pipeline package.

``rapidpipe`` is the import package of the ``rapid-pipeline`` distribution:
Roman Alerts Promptly from Image Differencing. It has eight subpackages --
``stages`` (one module per stage, each exporting ``run(job)``),
``products`` (identifiers, kinds, storage and spatial derivations),
``db`` (the connection), ``science`` (the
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

Importing the package makes the process-wide settings that must hold
before any other library acts. Two keep a pipeline process from contacting
an outside host on a library's own initiative. They are made here because
every way a pipeline process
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
  seconds in and again with back-off (onnxruntime 1.32.0, traced
  2026-12-08). The variable must be set
  before onnxruntime is first imported, by anything, which is why it is
  here and not where the difference stage creates its session:
  ``onnxruntime.disable_telemetry_events()`` comes after the import has
  queued its first event, and the same trace showed the upload attempts
  unchanged under it.

A third setting is made here for the same reason of order, and for another
purpose: an AWS client that names no retry setting of its own retries as
every run so far has.

- botocore's retry mode is ``legacy`` (``AWS_RETRY_MODE`` in the
  environment, unless the environment already sets it). botocore 1.44.0
  made ``standard`` the default mode, which gives a call three attempts
  where ``legacy`` gives five and backs off and classifies errors
  differently (read on botocore 1.44.23, 2027-01-01: a client made with
  no setting reports ``standard``; ``DEFAULT_MAX_ATTEMPTS`` is 3 and the
  legacy table's is 5). The pipeline's S3, Batch, Secrets Manager and most
  of its SSM clients name no retry setting, so a new botocore would have
  changed how each behaves under throttling with nothing to show it, and
  every throughput and failure figure to date was measured under
  ``legacy``. A client that passes its own ``retries``, as the parameter
  read in ``rapidpipe.db.connection`` does, is unaffected, and a process
  started with ``AWS_RETRY_MODE`` set keeps its value. Moving to
  ``standard`` is then a measured change, not a side effect of a relock.
"""

import os as _os

from astropy.utils import iers as _iers

__version__ = "0.1.0"

_iers.conf.auto_download = False
_os.environ["ORT_DISABLE_TELEMETRY"] = "1"
_os.environ.setdefault("AWS_RETRY_MODE", "legacy")
