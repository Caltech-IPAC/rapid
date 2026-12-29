"""What a duty is failing on, in the one form every duty's pass line carries and ``vpo status`` shows.

``did["failing"]`` is empty when nothing is failing, else ``count``, the things now failing, and
``reasons``, the commonest first and at most :data:`REASONS`: each a ``reason``, one line cut to
:data:`LENGTH` characters, with the ``count`` that share it. It never carries a tool's output. The
full reason stays in the duty's own record, which its row's text names.
"""

from __future__ import annotations

import re
from collections import Counter
from typing import Iterable

REASONS = 5
LENGTH = 160
#: How a tool's failure leads into the output it quotes (``science.difference.tools.ToolFailed``).
_OUTPUT = re.compile(r"[;,]?\s*its last \d+ output lines:.*")


def cut(text: str, length: int) -> str:
    return text if len(text) <= length else text[:length - 3].rstrip() + "..."


def _line(reason: str | None) -> str:
    first = ((reason or "").strip().splitlines() or [""])[0]
    return cut(_OUTPUT.sub("", first).strip() or "no reason recorded", LENGTH)


def summary(reasons: Iterable[str | None]) -> dict:
    """The summary of ``reasons``, one for each thing failing."""
    shared = Counter(map(_line, reasons))
    if not shared:
        return {}
    return {"count": shared.total(), "reasons": [{"reason": r, "count": n} for r, n in shared.most_common(REASONS)]}
