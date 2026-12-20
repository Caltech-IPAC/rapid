"""Where the VPO's duties keep what they learn and their own state: a directory or an S3 prefix."""

from __future__ import annotations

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

    def put_new(self, key: str, body: bytes) -> bool:
        """Write ``body`` at ``key`` unless something is there; True when written."""
        if self.s3:
            try:
                self.client.put_object(Bucket=self.bucket, Key=self.prefix + key, Body=body, IfNoneMatch="*")
            except Exception as e:  # botocore's ClientError, by shape
                if storage.client_error_code(e) in ("PreconditionFailed", "412"):
                    return False
                raise
            return True
        if (self.dir / key).exists():
            return False
        self.put(key, body)
        return True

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
