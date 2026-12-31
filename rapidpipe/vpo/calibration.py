"""The calibration duty: the STScI calibration reference files the pipeline reads, as the command
``sync-crds`` keeps them.

The work is ``sync-crds``'s, called: :func:`rapidpipe.science.crds.sync` asks Roman's CRDS server
which ePSF, pixel-area, distortion and photometric (``photom``) files the operational context names, copies into
``<catalogs bucket>/crds/`` each one the store lacks, one request at a time, and replaces nothing.
A second pass with nothing changed at CRDS asks the server the same small questions and copies
nothing. ``--dry`` asks them and copies nothing.

The backlog
-----------
``backlog`` is the number of files the operational context names that the store lacks after the
pass: zero after a pass that worked, and for a dry pass the files a pass would copy. Their age is
not known: CRDS records no time a file joined a context, and a file is copied by the first pass
that finds it missing, so one is outstanding only while passes fail, and the time since the last
pass that worked (the duty's freshness, in ``vpo status``) bounds it.
"""

from __future__ import annotations

from rapidpipe.vpo.store import Store

AT = "14:20"          # the duty's hour, UTC


def destination() -> str:
    """The store: ``s3://<the environment's catalogs bucket>/crds``."""
    from rapidpipe.science import references
    return f"s3://{references.bucket(references.DEFAULTS['bucket_parameter'], references.BUCKET_VARIABLE)}/crds"


def sync(dest: str, dry: bool) -> dict:
    """The command's work: ``sync-crds --dest DEST`` with its defaults."""
    from rapidpipe.science import crds
    return crds.sync(dest, dry=dry)


def work(store: Store, dry: bool) -> dict:
    """One pass: copy what the operational context names and the store lacks."""
    record = sync(destination(), dry)
    kinds = record["kinds"].values()
    return {"context": record["context"], "named": sum(k["named"] for k in kinds),
            "copied": sum(k["copied"] for k in kinds), "index_written": record.get("index_written", False),
            "failing": {}, "backlog": sum(k["named"] - k["present"] - k["copied"] for k in kinds), "oldest_hours": None}
