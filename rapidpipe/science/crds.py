"""CRDS as the supply job sees it: what the operational context names, and the copy into the store.

No pipeline job calls this module. The one caller is the daily supply job
(``python -m rapidpipe.science.catalogs.store sync-crds``, :func:`sync`),
which is the pipeline's only client of the CRDS server: one process, one
request at a time. Jobs read the store it fills
(:mod:`rapidpipe.science.references`).

What a context names is read from CRDS's own mapping files, fetched by
name as text (``<server>/unchecked_get/mappings/roman/<name>``): the
context (``roman_0077.pmap``) names the WFI instrument mapping, that names
one reference mapping per type (``roman_wfi_area_0006.rmap``), and a
reference mapping lists every file of its type with what it applies to and
from when. So a run makes one request for the context's name, one per
mapping (six) and one for the files' sizes and checksums, then one per
file the store lacks; never one per detector.
"""

from __future__ import annotations

import ast
import base64
import gzip
import hashlib
import json
import logging
import re
import tempfile
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from rapidpipe.products import storage
from rapidpipe.science.references import INDEX_PREFIX, KINDS, newest_index

log = logging.getLogger(__name__)

SERVER = "https://roman-crds.stsci.edu"
#: Seconds a request may wait on the server before it is given up: a query or a mapping, a file.
TIMEOUT_S, DOWNLOAD_TIMEOUT_S = 60.0, 300.0
#: Sent with every request, so the server's operators can tell the supply job from a job fleet.
USER_AGENT = "rapidpipe-sync-crds"
#: The WFI detectors an area index lists.
DETECTORS = tuple(f"WFI{n:02d}" for n in range(1, 19))

_MAPPING = re.compile(r"roman[a-z0-9_]*\.(pmap|imap|rmap)")
_REFERENCE = re.compile(r"roman_wfi_[a-z0-9_]+\.asdf")


class CRDSError(RuntimeError):
    """CRDS gave no usable answer, or a file it served is not the one it describes."""


def _open(request, timeout: float):
    """The one place a request leaves this process (a test refuses or replaces it)."""
    return urllib.request.urlopen(request, timeout=timeout)


def call(server: str, method: str, params: list, timeout: float = TIMEOUT_S):
    """Call one CRDS JSON-RPC method and return its result; :class:`CRDSError` when there is none."""
    body = json.dumps({"jsonrpc": "1.0", "method": method, "params": params, "id": 1}).encode()
    request = urllib.request.Request(server.rstrip("/") + "/json/", data=body,
                                     headers={"Content-Type": "application/json", "User-Agent": USER_AGENT})
    try:
        with _open(request, timeout) as reply:
            answer = json.load(reply)
    except (OSError, ValueError) as error:          # no connection, a timeout, an HTTP error, not JSON
        raise CRDSError(f"CRDS {method}: {type(error).__name__}: {error}") from error
    if not isinstance(answer, dict) or answer.get("error") or "result" not in answer:
        raise CRDSError(f"CRDS {method}: {answer.get('error') if isinstance(answer, dict) else answer!r}")
    result = answer["result"]
    if isinstance(result, dict) and "crds_encoded" in result:    # the server's wrapping of a large result
        result = json.loads(gzip.decompress(base64.b64decode(result["crds_payload"])))
    return result


def mapping_text(server: str, name: str) -> str:
    """A CRDS mapping file's text, fetched by name."""
    if not _MAPPING.fullmatch(name):
        raise CRDSError(f"{name!r} is not a Roman CRDS mapping name")
    request = urllib.request.Request(f"{server.rstrip('/')}/unchecked_get/mappings/roman/{name}",
                                     headers={"User-Agent": USER_AGENT})
    try:
        with _open(request, TIMEOUT_S) as reply:
            return reply.read().decode()
    except (OSError, ValueError) as error:
        raise CRDSError(f"CRDS mapping {name}: {type(error).__name__}: {error}") from error


def parse_mapping(text: str) -> tuple[dict, dict]:
    """A mapping file's ``header`` and ``selector``, read as literals and never run.

    A context's or an instrument's selector is ``{key: mapping name}``. A
    reference mapping's is ``{match: {useafter: file name}}``, its
    ``Match(...)`` and ``UseAfter(...)`` wrappers dropped; a match with no
    file is ``N/A`` in place of the inner table.
    """
    def literal(node):
        if isinstance(node, ast.Call) and len(node.args) == 1:
            return literal(node.args[0])
        if isinstance(node, ast.Dict):
            return {ast.literal_eval(key): literal(value) for key, value in zip(node.keys, node.values)}
        return ast.literal_eval(node)

    try:
        found = {node.targets[0].id: node.value for node in ast.parse(text).body
                 if isinstance(node, ast.Assign) and isinstance(node.targets[0], ast.Name)}
        return literal(found["header"]), literal(found["selector"])
    except (SyntaxError, ValueError, KeyError) as error:
        raise CRDSError(f"not a CRDS mapping: {type(error).__name__}: {error}") from error


def entries(header: dict, selector: dict) -> list[dict]:
    """A reference mapping's files: each ``{"match": {...}, "useafter": ..., "name": ...}``.

    ``match`` is keyed by the last part of each match parameter's name
    (``DETECTOR``, ``OPTICAL_ELEMENT``) and ``useafter`` is
    ``YYYY-MM-DDTHH:MM:SS``. A match or a date with no file (``N/A``) is left out.
    """
    keys = [parameter.rsplit(".", 1)[-1] for parameter in header["parkey"][0]]
    found = []
    for match, dated in selector.items():
        values = (match,) if isinstance(match, str) else tuple(match)
        if not isinstance(dated, dict) or len(values) != len(keys):
            continue
        for useafter, name in dated.items():
            if _REFERENCE.fullmatch(str(name)):
                found.append({"match": dict(zip(keys, values)), "useafter": str(useafter).replace(" ", "T")[:19],
                              "name": name})
    return found


def listing(server: str, context: str = "") -> dict:
    """What a context names of each of the store's kinds; ``context`` empty is the operational one.

    Returns ``{"context": <pmap>, "kinds": {kind: {"rmap": <name>,
    "entries": [...]}}}`` (:func:`entries`).
    """
    context = context or str(call(server, "get_default_context", ["roman", "operational"]))
    instruments = {str(k).upper(): v for k, v in parse_mapping(mapping_text(server, context))[1].items()}
    types = {str(k).upper(): v for k, v in parse_mapping(mapping_text(server, instruments["WFI"]))[1].items()}
    kinds = {}
    for kind in KINDS:
        rmap = types[kind.upper()]
        kinds[kind] = {"rmap": rmap, "entries": entries(*parse_mapping(mapping_text(server, rmap)))}
    return {"context": context, "kinds": kinds}


def area_maps(found: list[dict]) -> list[dict]:
    """The area index's rows from the area mapping's entries: one per detector, date and file, sorted."""
    rows = set()
    for entry in found:
        named = str(entry["match"].get("DETECTOR", "N/A"))
        detectors = DETECTORS if named in ("N/A", "*") else tuple(d for d in named.split("|") if d in DETECTORS)
        rows |= {(detector, entry["useafter"], entry["name"]) for detector in detectors}
    return [{"detector": d, "useafter": u, "name": n} for d, u, n in sorted(rows)]


def download(server: str, name: str, directory: Path, size: int, sha1sum: str) -> Path:
    """The reference ``name`` fetched into ``directory``; :class:`CRDSError` unless it has CRDS's size and SHA-1.

    A file is written to the store once and never replaced, so a short or
    damaged download must not reach it.
    """
    target, digest = directory / name, hashlib.sha1()
    request = urllib.request.Request(f"{server.rstrip('/')}/unchecked_get/references/roman/{name}",
                                     headers={"User-Agent": USER_AGENT})
    try:
        with _open(request, DOWNLOAD_TIMEOUT_S) as reply, target.open("wb") as stream:
            while chunk := reply.read(1 << 20):
                digest.update(chunk)
                stream.write(chunk)
    except (OSError, ValueError) as error:
        raise CRDSError(f"CRDS reference {name}: {type(error).__name__}: {error}") from error
    if target.stat().st_size != size or digest.hexdigest() != sha1sum:
        raise CRDSError(f"CRDS reference {name}: fetched {target.stat().st_size} bytes with SHA-1 "
                        f"{digest.hexdigest()}, CRDS describes {size} bytes with {sha1sum}")
    return target


def sync(dest: str, server: str = SERVER, context: str = "", max_bytes: int = 100 * 10 ** 9,
         dry: bool = False) -> dict:
    """Copy into the store every ePSF, area, distortion and photometric reference a context names
    and the store lacks.

    One request to the server at a time. A name already in the store is
    skipped without a download; each new file is written by conditional
    create (its bytes checked against CRDS's size and SHA-1 first), and a
    name that turns out to be in the store with other bytes is an error.
    A new area index is written last, under a new name, only when the
    selection (the files or the dates they apply from) differs from the
    newest index's. Nothing is replaced or deleted.

    Parameters
    ----------
    dest : str
        The store's root, ``s3://bucket/prefix`` or a directory, holding
        ``epsf/``, ``area/``, ``distortion/`` and ``photom/``.
    server : str
        The CRDS server.
    context : str
        A context to copy (``roman_0077.pmap``); empty is the operational one.
    max_bytes : int
        The run copies nothing and raises when what it would download is
        larger than this.
    dry : bool
        Ask the server what the context names and compare it with the store,
        then return the record with nothing copied or written.

    Returns
    -------
    dict
        The context, and per kind the mapping, the files named with their
        bytes, those already present and those copied; the newest index's
        name and whether this run wrote it; the seconds taken.
    """
    from rapidpipe.science.catalogs.store import Store

    started = time.monotonic()
    store = Store(dest)
    named = listing(server, context)
    wanted = {kind: sorted({e["name"] for e in named["kinds"][kind]["entries"]}) for kind in KINDS}
    every = sorted({name for names in wanted.values() for name in names})
    info = call(server, "get_file_info_map", ["roman", every, ["sha1sum", "size"]]) if every else {}
    for name in every:
        if not isinstance(info.get(name), dict) or "size" not in info[name] or "sha1sum" not in info[name]:
            raise CRDSError(f"CRDS describes {name} as {info.get(name)!r}, without a size and SHA-1")
    held = {kind: {Path(rel).name for rel in store.list_files(kind)} for kind in KINDS}
    missing = {kind: [n for n in wanted[kind] if n not in held[kind]] for kind in KINDS}
    record = {"context": named["context"], "kinds": {}}
    for kind in KINDS:
        record["kinds"][kind] = {
            "rmap": named["kinds"][kind]["rmap"], "named": len(wanted[kind]),
            "named_bytes": sum(int(info[n]["size"]) for n in wanted[kind]),
            "present": len(wanted[kind]) - len(missing[kind]), "copied": 0, "copied_bytes": 0,
            "to_copy_bytes": sum(int(info[n]["size"]) for n in missing[kind])}
        log.info("sync-crds %s: %s", kind, record["kinds"][kind])
    to_copy = sum(k["to_copy_bytes"] for k in record["kinds"].values())
    if dry:
        record["seconds"] = round(time.monotonic() - started, 1)
        return record
    if to_copy > max_bytes:
        raise CRDSError(f"{named['context']} names {to_copy} bytes the store lacks, over the limit of "
                        f"{max_bytes}; nothing copied: {json.dumps(record['kinds'])}")
    with tempfile.TemporaryDirectory(prefix="rapidpipe-sync-crds-") as scratch:
        for kind in KINDS:
            for name in missing[kind]:
                path = download(server, name, Path(scratch), int(info[name]["size"]), info[name]["sha1sum"])
                _create(store, f"{kind}/{name}", path.read_bytes())
                record["kinds"][kind]["copied"] += 1
                record["kinds"][kind]["copied_bytes"] += path.stat().st_size
                path.unlink()
                log.info("sync-crds %s: copied %s", kind, name)
    maps = area_maps(named["kinds"]["area"]["entries"])
    newest = newest_index(sorted(held["area"]))
    record["index"], record["index_written"] = newest, False
    if newest is None or json.loads(store.read_text(f"area/{newest}"))["maps"] != maps:
        body = json.dumps({"context": named["context"], "rmap": named["kinds"]["area"]["rmap"], "maps": maps},
                          indent=1) + "\n"
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        record["index"] = f"{INDEX_PREFIX}{stamp}-{hashlib.sha256(body.encode()).hexdigest()[:12]}.json"
        _create(store, f"area/{record['index']}", body.encode())
        record["index_written"] = True
    record["seconds"] = round(time.monotonic() - started, 1)
    return record


def _create(store, rel: str, data: bytes) -> None:
    """Write ``data`` under ``rel`` once; a name already there is left, and is an error unless it holds ``data``."""
    try:
        store.put_bytes(rel, data, create_once=True)
    except Exception as error:  # noqa: BLE001 - ClientError-shaped
        if not isinstance(error, FileExistsError) and storage.client_error_code(error) != "PreconditionFailed":
            raise
        if store.stored_md5(rel) != hashlib.md5(data).hexdigest():
            raise CRDSError(f"{store.root}/{rel} is in the store with other bytes than CRDS serves; "
                            f"nothing replaced") from error
