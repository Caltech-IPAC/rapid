# ported-from: none
"""The calibration inputs a run names: which they are, and whether one named is there and unchanged.

A version label's run names, in its settings' ``[calibration]`` table, each calibration input its
jobs and its dataset's imports read, so none of them reads whatever is newest or installed on the
day (:mod:`rapidpipe.vpo.products` writes the names, when the label is made). An empty name is none:
a run of no label names nothing.

- ``area_index``: the pixel-area index, by its file name in the area store, which carries a hash of
  its content (:func:`rapidpipe.science.references.area_index` reads and checks it);
- ``psf_set``: the science PSFs and their oversampled stamps, a ``name`` and a ``prefix`` under the
  inputs bucket;
- ``reference_psf_set``: the reference PSF set, a ``prefix`` under the same bucket, its name being
  ``[difference] reference_psf_set``, by which the stages read it;
- ``gaia``, ``ned``, ``lvs``: a catalogue copy, a ``version`` and a ``prefix`` under the catalogs bucket.

Nothing fixes what a prefix holds, so each of those has a ``digest`` too (:func:`digest`): of the
listing of what is read under the prefix, every object's key, size and entity tag. The import that
reads the prefix compares it (:func:`check`) and is refused, naming the input, when it differs.
"""

from __future__ import annotations

import hashlib
from typing import Any
from urllib.parse import unquote, urlparse

from rapidpipe.products import storage
from rapidpipe.science.references import ChangedInput

#: The inputs named by a prefix: the parts of the prefix that are the input's.
PARTS = {"psf_set": ("phavg/", "oversampled/"), "reference_psf_set": ("phavg_ref/",),
         "gaia": ("",), "ned": ("",), "lvs": ("lvs/",)}
#: The part of an input's prefix that is another input's: the NED copy holds the LVS one.
NOT_ITS = {"ned": "lvs/"}
#: The inputs that are catalogue copies, under the catalogs bucket; the others are under the inputs bucket.
CATALOGS = ("gaia", "ned", "lvs")


def named(settings: dict) -> dict[str, Any]:
    """The inputs a run with ``settings`` names: ``area_index`` a file name, each other a table of
    ``prefix``, ``digest`` and ``name`` or ``version``. Empty for a run that names none."""
    table = settings.get("calibration") or {}
    found: dict[str, Any] = {"area_index": table["area_index"]} if table.get("area_index") else {}
    for kind in PARTS:
        if (table.get(kind) or {}).get("prefix"):
            found[kind] = dict(table[kind])
    if "reference_psf_set" in found:
        found["reference_psf_set"]["name"] = settings.get("difference", {}).get("reference_psf_set", "")
    return found


def needed(settings: dict) -> list[str]:
    """The inputs the jobs and imports of a run with ``settings`` read."""
    packet = settings.get("packet", {})
    return [*(["area_index"] if settings.get("pixel_area_map", {}).get("lookup") else []), "psf_set",
            *(["reference_psf_set"] if settings.get("difference", {}).get("reference_psf_set") else []),
            *(kind for kind in CATALOGS if packet.get(f"{kind}_match"))]


def shown(entry: Any) -> str:
    """A named input in a few words, for a person; ``(none)`` for one not named."""
    if not isinstance(entry, dict):
        return entry or "(none)"
    return f"{entry.get('name') or entry.get('version')} ({entry['prefix']}, {entry.get('digest', '')[:19]})"


def _listing(url: str) -> list[tuple[str, int, str]]:
    """Every object under the prefix ``url`` (``s3://``, or a directory's ``file://``): its key under
    it, size and entity tag (the MD5 of a local file)."""
    parsed = urlparse(url)
    if parsed.scheme == "file":
        from pathlib import Path
        root = Path(unquote(parsed.path))
        return [(p.relative_to(root).as_posix(), p.stat().st_size, hashlib.md5(p.read_bytes()).hexdigest())
                for p in root.rglob("*") if p.is_file()]
    if parsed.scheme != "s3" or not parsed.netloc:
        raise ValueError(f"{url!r} is neither a file:// nor an s3://bucket/ URL")
    prefix = parsed.path.strip("/") + "/"
    client, found, token = storage.s3_client(), [], None
    while True:
        page = client.list_objects_v2(Bucket=parsed.netloc, Prefix=prefix, **({"ContinuationToken": token} if token else {}))
        found += [(o["Key"][len(prefix):], o["Size"], o["ETag"].strip('"')) for o in page.get("Contents", [])]
        if not page.get("IsTruncated"):
            return found
        token = page["NextContinuationToken"]


def digest(kind: str, url: str) -> str | None:
    """``sha256:`` and the hash of the listing of the input ``kind`` under the prefix ``url``; None
    when a part of it holds nothing."""
    lines = []
    for part in PARTS[kind]:
        held = sorted((part + key, size, tag) for key, size, tag in _listing(url.rstrip("/") + "/" + part)
                      if not (kind in NOT_ITS and (part + key).startswith(NOT_ITS[kind])))
        if not held:
            return None
        lines += [f"{key}\t{size}\t{tag}\n" for key, size, tag in held]
    return "sha256:" + hashlib.sha256("".join(lines).encode()).hexdigest()


def check(kind: str, name: str, url: str, expected: str) -> None:
    """:class:`ChangedInput`, naming the input, unless what is under ``url`` is what was named."""
    held = digest(kind, url)
    if held != expected:
        raise ChangedInput(f"calibration input {kind} {name}: " + (
            f"{url} does not hold it" if held is None else
            f"what {url} holds is not what the label named (its listing is {held[:19]}, not {expected[:19]})"))
