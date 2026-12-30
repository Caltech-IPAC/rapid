"""Write ``apertures.json``, the detector geometry this package carries, from an installed pysiaf.

    python -m roman_footprint.make_apertures [OUT]

pysiaf is needed only here. The package reads the file it wrote, so a footprint does not change with
the pysiaf an environment happens to hold: pysiaf 0.29.0 carries Roman's pre-flight detector positions
and 0.30.0 the flight ones.

The file and this module are temporary. The pipeline's Python environment pins pysiaf 0.29.0
(rapid_systems, ``rpms/rapid-python``); once that pin is at 0.30.0 or later, :mod:`roman_footprint.geometry`
reads the geometry from pysiaf itself and both go.
"""

from __future__ import annotations

import json
import pathlib
import sys


#: Written into the file, which as JSON can carry no comment.
NOTE = ("Temporary: a copy of pysiaf's Roman detector geometry, kept until the pipeline's Python environment "
        "pins pysiaf 0.30.0 or later (it pins 0.29.0, the pre-flight positions). Then roman_footprint reads "
        "pysiaf and this file goes. Written by roman_footprint.make_apertures; do not edit by hand.")


def table() -> dict:
    import pysiaf
    from pysiaf import constants

    siaf = pysiaf.Siaf("Roman")
    reference = {name: {"v2": float(a.V2Ref), "v3": float(a.V3Ref), "v3_idl_yangle": float(a.V3IdlYAngle)}
                 for name, a in ((n, siaf[n]) for n in siaf.apernames)}
    corners = {}
    for n in range(1, 19):
        v2, v3 = siaf[f"WFI{n:02d}_FULL"].corners("tel", rederive=True)
        corners[f"WFI{n:02d}"] = [[float(a), float(b)] for a, b in zip(v2, v3)]
    return {"note": NOTE, "source": {"pysiaf": pysiaf.__version__, "release": constants.ROMAN_PRD_VERSION},
            "reference": reference, "corners": corners}


def main() -> int:
    out = pathlib.Path(sys.argv[1]) if len(sys.argv) > 1 else pathlib.Path(__file__).with_name("apertures.json")
    out.write_text(json.dumps(table(), indent=1) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
