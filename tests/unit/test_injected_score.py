"""The injected-score duty without a database: who reads the truth, where a published file is read, and the printed report."""

from __future__ import annotations

import ast
from pathlib import Path

from rapidpipe.science.injection import score
from rapidpipe.vpo import injected_score, run_rows
from tests.unit.test_injection_score import opportunities

PACKAGE = Path(run_rows.__file__).resolve().parents[1]


def _names(path: Path) -> set[str]:
    """Every module ``path`` imports, and each name it imports from one, dotted."""
    out = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            out |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            out |= {f"{node.module}.{a.name}" for a in node.names}
    return out


def test_no_stage_and_no_other_duty_imports_the_score():
    """The truth is opened by the score's own code: the duty's, and the scripts' outside the package."""
    readers = {"rapidpipe.science.injection.score", "rapidpipe.vpo.run_rows", "rapidpipe.vpo.injected_score"}
    using = {str(p.relative_to(PACKAGE)) for p in PACKAGE.rglob("*.py")
             if any(n == r or n.startswith(r + ".") for n in _names(p) for r in readers)}
    assert using == {"vpo/__init__.py", "vpo/injected_score.py", "vpo/run_rows.py", "cli/vpo.py"}


def test_a_published_file_is_read_where_its_manifest_says_it_was_put():
    body = {"difference": {"paths": {"work_subdirectory": "diff"}}}
    row = {"prefix": "s3://kept/a/", "expiring": "s3://expiring/a/", "files": ["x.fits", "x.parquet"],
           "stored": [{"path": "diff/x.fits", "store": "own"}, {"path": "diff/x.parquet", "store": "expiring"}]}
    assert run_rows._published(row, body) == ["s3://kept/a/diff/x.fits", "s3://expiring/a/diff/x.parquet"]
    old = {**row, "expiring": None, "stored": None}                      # a manifest with no inventory: one root
    assert run_rows._published(old, body) == ["s3://kept/a/diff/x.fits", "s3://kept/a/diff/x.parquet"]


def test_the_printed_score_says_what_the_delivered_sides_alerts_stand_for_and_every_figure():
    rows = opportunities(("new", 22.1, 0.9), ("new", 22.2, 0.3), ("burst", 23.1, None), ("steady", 22.0, 0.95))
    said = {"label": "v9", "run": 1, "injected_run": 2, "injected": "2", "score": score.report(rows, [0.1] * 200, 1),
            "pairs": {"admitted": 5, "paired": 1, "unpaired": {injected_score.NO_TWIN: 1}, "unscored": {"ended": 1, "in work": 2}}}
    printed = injected_score.text(said)
    for part in ("5 admitted, 1 paired and scored, 1 unpaired (1: its delivered side failed), 3 unscored (1 ended, 2 in work)",
                 "200.0 alerts an image", "stand in for false ones", "at 100, above 0.1000", "AB 22.0 to 22.5", "2 (1.000)",
                 "half recovered", "median 1.050", "steady sources: 1 alerted, of 1 opportunities"):
        assert part in printed, part
    none = injected_score.text({**said, "score": None})
    assert "no pair is paired and scored" in none and "nan" not in printed + none
