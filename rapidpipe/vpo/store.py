"""Where the VPO's duties keep what they learn and their own state: a directory or an S3 prefix."""

from __future__ import annotations

import datetime
import json
from pathlib import Path

from rapidpipe.products import storage


class Store:
    """A directory or an S3 prefix, addressed by key. Nothing here deletes."""

    def __init__(self, root: str):
        self.root = root
        self.s3 = root.startswith("s3://")
        if self.s3:
            self.bucket, _, prefix = root[5:].partition("/")
            self.prefix = prefix.rstrip("/") + "/" if prefix else ""
            self.client = storage.s3_client()
        else:
            self.dir = Path(root)

    def put(self, key: str, body: bytes) -> None:
        """Write ``body`` at ``key``, replacing what is there."""
        if self.s3:
            self.client.put_object(Bucket=self.bucket, Key=self.prefix + key, Body=body)
            return
        path = self.dir / key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)

    def put_new(self, key: str, body: bytes, metadata: dict[str, str] | None = None) -> bool:
        """Write ``body`` at ``key`` unless something is there; True when written. ``metadata``
        (short ASCII strings) is the object's own on S3, a ``.meta/<key>.json`` beside a directory's."""
        if self.s3:
            try:
                self.client.put_object(Bucket=self.bucket, Key=self.prefix + key, Body=body, IfNoneMatch="*",
                                       Metadata=metadata or {})
            except Exception as e:  # botocore's ClientError, by shape
                if storage.client_error_code(e) in ("PreconditionFailed", "412"):
                    return False
                raise
            return True
        if (self.dir / key).exists():
            return False
        if metadata:
            self.put(f".meta/{key}.json", json.dumps(metadata).encode())
        self.put(key, body)
        return True

    def head(self, key: str) -> dict | None:
        """``bytes``, ``metadata`` and ``modified`` (when last written, a UTC datetime) of the object
        at ``key``, or None when nothing is there."""
        if self.s3:
            try:
                reply = self.client.head_object(Bucket=self.bucket, Key=self.prefix + key)
            except Exception as e:
                if storage.is_not_found(e):
                    return None
                raise
            return {"bytes": reply["ContentLength"], "metadata": reply.get("Metadata") or {},
                    "modified": reply["LastModified"].astimezone(datetime.timezone.utc)}
        path = self.dir / key
        if not path.is_file():
            return None
        meta = self.dir / ".meta" / f"{key}.json"
        return {"bytes": path.stat().st_size, "metadata": json.loads(meta.read_text()) if meta.is_file() else {},
                "modified": datetime.datetime.fromtimestamp(path.stat().st_mtime, datetime.timezone.utc)}

    def get(self, key: str) -> bytes | None:
        """The bytes at ``key``, or None when nothing is there."""
        if self.s3:
            try:
                return self.client.get_object(Bucket=self.bucket, Key=self.prefix + key)["Body"].read()
            except Exception as e:
                if storage.is_not_found(e):
                    return None
                raise
        path = self.dir / key
        return path.read_bytes() if path.is_file() else None

    def keys(self, prefix: str) -> list[str]:
        if self.s3:
            pages = self.client.get_paginator("list_objects_v2").paginate(Bucket=self.bucket, Prefix=self.prefix + prefix)
            return sorted(o["Key"][len(self.prefix):] for p in pages for o in p.get("Contents", []))
        return sorted(k for k in (str(f.relative_to(self.dir)) for f in self.dir.rglob("*") if f.is_file()) if k.startswith(prefix))
