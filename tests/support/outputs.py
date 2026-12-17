"""A declared output of an attempt, for a test whose publisher's reads and loads are faked."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq


def one_row_output(path: Path, table: str) -> dict:
    """Write a one-row Parquet file at ``path``; return its entry in the manifest's ``outputs``."""
    pq.write_table(pa.table({"table": [table]}), path)
    return {"table": table, "path": path.name, "rows": 1,
            "checksum": "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()}
