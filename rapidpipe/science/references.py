"""The reference store: the pipeline's own copies of the STScI reference files its jobs read.

A job never asks STScI for a reference file. The four
kinds the pipeline reads (the ePSF, the pixel area map and the distortion
reference, which its stages read, and the photometric reference, ``photom``,
which ``rapidpipe inject`` reads beside the ePSF) are kept by their CRDS
names under one prefix per kind, each
written once and never replaced, and one serial daily job supplies them
(:func:`rapidpipe.science.crds.sync`, ``python -m
rapidpipe.science.catalogs.store sync-crds``). A job that needs a file the
store lacks is told so by :class:`MissingReference`, which names the file
and the store; what the job then does is the stage's (the psf job and the
intake fail, the packet job issues its set calibrated by zero point alone).

Where a kind's prefix is (:func:`location`), the first that is set:

1. the run's own override, ``[psf] epsf_cache`` for the ePSF and
   ``[pixel_area_map] store`` for the area maps and their index;
2. ``[crds_store] root``, a prefix holding ``epsf/``, ``area/`` and
   ``distortion/`` (a local walkthrough's ``file://`` directory);
3. the deployment's own: the bucket the SSM parameter ``[crds_store]
   bucket_parameter`` names, under ``[crds_store] key``, as
   ``[difference.rubrat]`` finds its model.

A run whose stored settings have no ``[crds_store]`` table reads the
third, by :data:`DEFAULTS`.

The deployment's bucket reaches a Batch job in its environment
(:func:`bucket`): the job definition sets :data:`BUCKET_VARIABLE`, so no job
asks Parameter Store as it starts, where thousands starting together meet
the account's limit of 40 reads a second. A process without the variable
that is not a Batch job (a person's shell, the daily supply job) reads the
parameter.

The area prefix also holds the index the flight intake chooses a map by:
per detector, every ``area`` reference of the operational CRDS context
with the date it applies from. An index is never replaced either, so each
has a name of its own, ``index-<UTC time written>-<hash>.json``, and a
reader takes the one its run names (``[calibration] area_index``, a version
label's; :mod:`rapidpipe.science.inputs`) or, when it names none, the newest
(:func:`area_index`). A store made by hand for one run may hold the one
fixed ``index.json`` instead.

The same bucket holds the kernel sets kete is imported with, one prefix per
set under ``kete/`` (:func:`kernel_set`; :mod:`rapidpipe.science.alerts.kona`
stages and checks a set before it imports kete).

This module makes no request outside S3 and the deployment's parameter.
A stage hands :func:`read` and :func:`area_index` its own ``get``
(:func:`rapidpipe.foundation.prefix.get`), as the difference stage hands
the real/bogus model's reader its.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse

from rapidpipe.exitcodes import CommandExit, ExitCode
from rapidpipe.products import parameters, storage

#: The reference kinds the store holds, each a prefix under its root. No stage reads ``photom``; ``rapidpipe inject`` does.
KINDS = ("epsf", "area", "distortion", "photom")

#: ``[crds_store]`` of a run whose stored settings lack the table.
DEFAULTS = {"root": "", "bucket_parameter": "pipeline/s3/catalogs-bucket", "key": "crds"}

#: A run's own prefix for a kind, as ``(table, key)`` of its settings.
OVERRIDES = {"epsf": ("psf", "epsf_cache"), "area": ("pixel_area_map", "store")}

#: An index's name starts with this and ends ``.json``; a hand-made store's one index is LEGACY_INDEX.
INDEX_PREFIX, LEGACY_INDEX = "index-", "index.json"

#: ``[packet] ss_kernels`` of a run whose stored settings lack the key; the shipped base names the same set.
KERNEL_SET = "3.3.0-1"

_buckets: dict[str, str] = {}

#: The environment variable a Batch job definition gives the reference store's bucket in,
#: standing for the parameter ``[crds_store] bucket_parameter`` names (:func:`bucket`).
BUCKET_VARIABLE = "RAPIDPIPE_REFERENCES_BUCKET"


class MissingReference(FileNotFoundError):
    """The store does not hold a reference file a job needs; ``name`` is the file's and ``store`` the prefix."""

    def __init__(self, name: str, store: str):
        super().__init__(f"{name} is not in the reference store {store}")
        self.name, self.store = name, store


class ChangedInput(CommandExit):
    """A calibration input a run names is gone, or is no longer what was named (exit 65, never retried)."""

    def __init__(self, message: str):
        super().__init__(int(ExitCode.INPUT_REJECTED), message)


def location(settings: dict, kind: str, ssm: Any = None) -> str:
    """The prefix holding the references of ``kind`` for a run with ``settings``, without a trailing slash.

    ``ssm`` is a test's stand-in for the SSM client; the parameter is read
    once per process.
    """
    if kind not in KINDS:
        raise ValueError(f"{kind!r} is not one of the store's kinds {KINDS}")
    table, key = OVERRIDES.get(kind, ("", ""))
    own = settings.get(table, {}).get(key, "") if table else ""
    if own:
        return own.rstrip("/")
    store = {**DEFAULTS, **settings.get("crds_store", {})}
    if store["root"]:
        return f"{store['root'].rstrip('/')}/{kind}"
    return f"s3://{bucket(store['bucket_parameter'], BUCKET_VARIABLE, ssm)}/{store['key'].strip('/')}/{kind}"


def bucket(parameter: str, variable: str, ssm: Any = None) -> str:
    """A bucket of the deployment's: the environment's ``variable``, else what the SSM parameter holds.

    A Batch job definition sets ``variable``, so a job reads no parameter. A
    Batch job without it (``AWS_BATCH_JOB_ID`` set, the variable not) is a
    :class:`~rapidpipe.exitcodes.CommandExit` (exit 64, never retried) and
    does not fall back to the read: a fallback would go unnoticed until
    thousands of jobs start together. Any other process reads the
    parameter, once, under its own environment
    (:func:`rapidpipe.products.parameters.full_name`).
    """
    if os.environ.get(variable):
        return os.environ[variable]
    if os.environ.get("AWS_BATCH_JOB_ID"):
        raise CommandExit(int(ExitCode.USAGE),
                          f"{variable} is not in this Batch job's environment, and a Batch job reads no SSM"
                          f" parameter ({parameter}): the job definition sets it, or the run names the"
                          " location in its settings")
    parameter = parameters.full_name(parameter)
    if parameter not in _buckets:
        if ssm is None:
            import boto3
            ssm = boto3.client("ssm")
        _buckets[parameter] = ssm.get_parameter(Name=parameter)["Parameter"]["Value"]
    return _buckets[parameter]


def kernel_set(settings: dict, ssm: Any = None) -> str:
    """The prefix of the kete kernel set a run with ``settings`` reads, without a trailing slash.

    ``<root>/<[packet] ss_kernels>``: the root is ``[packet]
    ss_kernels_root`` when the run names one (a ``file://`` or ``s3://``
    prefix holding sets by name), else ``kete`` in the bucket ``[crds_store]
    bucket_parameter`` names. A set holds ``SHA256SUMS`` and the files it
    lists, each written once.
    """
    packet = settings.get("packet", {})
    root = packet.get("ss_kernels_root", "")
    if not root:
        parameter = {**DEFAULTS, **settings.get("crds_store", {})}["bucket_parameter"]
        root = f"s3://{bucket(parameter, BUCKET_VARIABLE, ssm)}/kete"
    return f"{root.rstrip('/')}/{packet.get('ss_kernels', KERNEL_SET)}"


def read(store: str, name: str, get: Callable[[str], Path]) -> Path:
    """A local path holding the store's file ``name``; :class:`MissingReference` when it has none.

    ``get`` gives a local path for a URL and raises ``FileNotFoundError``
    for an absent S3 object (:func:`rapidpipe.foundation.prefix.get`).
    """
    try:
        path = get(f"{store}/{name}")
    except FileNotFoundError:
        raise MissingReference(name, store) from None
    if not path.is_file():                      # a file:// store gives its own path unread
        raise MissingReference(name, store)
    return path


def names(store: str) -> list[str]:
    """The names directly under the prefix ``store``, sorted; none when the prefix is empty or absent."""
    if urlparse(store).scheme == "file":
        directory = Path(unquote(urlparse(store).path))
        return sorted(p.name for p in directory.iterdir() if p.is_file()) if directory.is_dir() else []
    parsed = urlparse(store)
    if parsed.scheme != "s3" or not parsed.netloc:
        raise ValueError(f"{store!r} is neither a file:// nor an s3://bucket/ URL")
    prefix = parsed.path.strip("/") + "/"
    client, found, token = storage.s3_client(), [], None
    while True:
        page = client.list_objects_v2(Bucket=parsed.netloc, Prefix=prefix, Delimiter="/",
                                      **({"ContinuationToken": token} if token else {}))
        found += [obj["Key"][len(prefix):] for obj in page.get("Contents", [])]
        if not page.get("IsTruncated"):
            return sorted(name for name in found if name and "/" not in name)
        token = page["NextContinuationToken"]


def newest_index(listed: list[str]) -> str | None:
    """The newest index among a prefix's names: the last ``index-*.json``, else ``index.json``, else None."""
    dated = sorted(n for n in listed if n.startswith(INDEX_PREFIX) and n.endswith(".json"))
    if dated:
        return dated[-1]
    return LEGACY_INDEX if LEGACY_INDEX in listed else None


#: The name of an index the supply job wrote, which ends with a hash of its content.
HASHED_INDEX = re.compile(rf"{INDEX_PREFIX}.+-([0-9a-f]{{12}})\.json")


def area_index(store: str, get: Callable[[str], Path], named: str = "") -> tuple[dict, str]:
    """The area store's index ``named``, else its newest, and its name; :class:`MissingReference`
    when the store lacks it, or has none. A named one whose content is not the one its name carries
    the hash of is :class:`ChangedInput`; the newest never stands in for it.

    The index is ``{"maps": [{"detector": "WFI16", "useafter":
    "2026-10-13T02:22:00", "name": "roman_wfi_area_0085.asdf"}, ...]}``.
    """
    if named:
        data, hashed = read(store, named, get).read_bytes(), HASHED_INDEX.fullmatch(named)
        if not hashed or hashlib.sha256(data).hexdigest()[:12] != hashed[1]:
            raise ChangedInput(f"calibration input area_index {named}: what {store} holds is not what its name says")
        return json.loads(data), named
    name = newest_index(names(store))
    if name is None:
        raise MissingReference(f"{INDEX_PREFIX}*.json", store)
    return json.loads(read(store, name, get).read_text()), name


def area_map_at(index: dict, detector: str, start: str) -> str | None:
    """The name of ``detector``'s map that applies at ``start`` (``YYYY-MM-DDTHH:MM:SS``), or None.

    The entry with the latest ``useafter`` at or before ``start``. An
    exposure earlier than every entry of its detector has no map: it is
    never given the nearest one.
    """
    usable = [(entry["useafter"][:19], entry["name"]) for entry in index["maps"]
              if entry["detector"] == detector and entry["useafter"][:19] <= start]
    return max(usable)[1] if usable else None
