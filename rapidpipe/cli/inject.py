"""``rapidpipe inject``: one L2 file's injected copy and its truth (``rapidpipe.science.injection.render``).

It reads the L2 file, the catalogue and the two references the file names (``<calibration>/epsf/<name>`` and
``<calibration>/photom/<name>``), each from the place given, and asks the CRDS server nothing. It writes, once:

- ``<destination>/catalog/truth/<file set>/<date>.parquet``, then
- ``<destination>/l2/<file set>/<date>.asdf``, the kept copies' layout, which intake reads as it reads theirs.

The copy is written last, so where there is a copy there is its truth. A copy already there at the same catalogue
version is left alone and reported; one at another version is refused, since a destination holds one version.
"""

from __future__ import annotations

import argparse
import json
import tempfile
from pathlib import Path, PurePosixPath
from typing import Any

from rapidpipe.exitcodes import CommandExit, ExitCode
from rapidpipe.foundation import prefix
from rapidpipe.foundation.loop import stem_ids
from rapidpipe.products.filters import rapid_filter_name
from rapidpipe.science import references
from rapidpipe.science.injection import catalogue, render
from rapidpipe.stages.intake import FIDS
from rapidpipe.vpo.store import Store


def add_parser(subparsers: Any) -> None:
    """Declare ``inject`` on ``rapidpipe``'s parser."""
    text = ("Render a synthetic catalogue's sources into a copy of one L2 file, and write the copy and its truth "
            "once. Every place is an s3:// URL or a local path.")
    inject = subparsers.add_parser("inject", help="Render synthetic sources into a copy of one L2 file.",
                                   description=text)
    inject.add_argument("--source", required=True, help="The L2 file, <root>/l2/<file set>/<date>.asdf.")
    inject.add_argument("--catalogue", required=True, action="append",
                        help="The catalogue, Parquet; repeat for one in several files.")
    inject.add_argument("--version", required=True, help="The catalogue's version; another in the file is refused.")
    inject.add_argument("--calibration", required=True,
                        help="The root holding the references by CRDS name, under epsf/ and photom/.")
    inject.add_argument("--destination", required=True, help="The root the copy (l2/) and its truth (catalog/truth/) go under.")


def _get(place: str) -> Path:
    return prefix.get(place) if "://" in place else Path(place)


def command(args: argparse.Namespace, make_psf: Any = render.ReferenceEPSF) -> int:
    """Make one copy, print one line of JSON and return the exit code."""
    name = PurePosixPath(args.source)
    file_set = name.parent.name
    ids = stem_ids(file_set)
    if ids is None or ids["reader"] != "soc-l2" or name.suffix != ".asdf":
        raise CommandExit(ExitCode.USAGE, f"{args.source} is not <root>/l2/<file set>/<date>.asdf")
    store = Store(args.destination)
    copy, truth = f"l2/{file_set}/{name.name}", f"catalog/truth/{file_set}/{name.stem}.parquet"
    said = {"file_set": file_set, "copy": copy, "version": args.version}
    if (body := store.get(truth)) is not None and (there := render.truth_version(body)) != args.version:
        raise CommandExit(ExitCode.INPUT_REJECTED,
                          f"{args.destination} holds {file_set} at catalogue version {there}, not {args.version}")
    if store.head(copy) is not None:
        print(json.dumps({**said, "written": False}))
        return int(ExitCode.SUCCESS)

    rows = []
    for place in args.catalogue:
        part, version = catalogue.read_catalogue(_get(place))
        if version != args.version:
            raise CommandExit(ExitCode.INPUT_REJECTED, f"{place} is version {version}, not {args.version}")
        rows += part

    def reference(kind: str, named: str) -> Path:
        try:
            return references.read(f"{args.calibration.rstrip('/')}/{kind}", named, _get)
        except references.MissingReference as error:
            raise CommandExit(ExitCode.INPUT_REJECTED, str(error)) from None

    with tempfile.TemporaryDirectory(prefix="rapidpipe-inject-") as scratch:
        out, table = Path(scratch) / "copy.asdf", Path(scratch) / "truth.parquet"
        found = render.render(_get(args.source), out, file_set, ids["name"], FIDS[rapid_filter_name(ids["filter"])],
                              rows, args.version, reference, make_psf)
        render.write_truth(found, args.version, table)
        store.put_new(truth, table.read_bytes())
        written = store.put_new(copy, out.read_bytes())
    print(json.dumps({**said, "written": written, "opportunities": len(found),
                      "rendered": sum(row["rendered"] for row in found)}))
    return int(ExitCode.SUCCESS)
