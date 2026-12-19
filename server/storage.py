"""Where trace files live: a local folder by default, or any S3-compatible bucket
(AWS S3, Cloudflare R2, Supabase Storage) when CP_BUCKET is set.

The database only holds metadata and a search index; trace bodies are objects,
gzipped, keyed by content hash.
"""
from __future__ import annotations

import gzip
import os
from pathlib import Path


class LocalStore:
    def __init__(self, root: str):
        self.root = Path(root)

    def _path(self, key: str) -> Path:
        p = (self.root / key).resolve()
        if self.root.resolve() not in p.parents:
            raise ValueError("bad key")
        return p

    def put(self, key: str, data: bytes):
        p = self._path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(p.suffix + ".tmp")
        tmp.write_bytes(data)
        tmp.replace(p)

    def get(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    def delete(self, key: str):
        self._path(key).unlink(missing_ok=True)


class S3Store:
    def __init__(self, bucket: str, prefix: str = "", endpoint_url: str | None = None, region: str | None = None):
        import boto3  # optional dependency

        self.bucket, self.prefix = bucket, prefix.strip("/")
        self.s3 = boto3.client("s3", endpoint_url=endpoint_url or None, region_name=region or None)

    def _k(self, key: str) -> str:
        return f"{self.prefix}/{key}" if self.prefix else key

    def put(self, key: str, data: bytes):
        self.s3.put_object(Bucket=self.bucket, Key=self._k(key), Body=data)

    def get(self, key: str) -> bytes:
        return self.s3.get_object(Bucket=self.bucket, Key=self._k(key))["Body"].read()

    def delete(self, key: str):
        self.s3.delete_object(Bucket=self.bucket, Key=self._k(key))


def from_env(default_root: str):
    bucket = os.environ.get("CP_BUCKET")
    if bucket:
        return S3Store(bucket, os.environ.get("CP_BUCKET_PREFIX", ""), os.environ.get("CP_S3_ENDPOINT"),
                       os.environ.get("CP_S3_REGION"))
    return LocalStore(os.environ.get("CP_DATA_DIR", default_root))


def put_text(store, key: str, text: str):
    store.put(key, gzip.compress(text.encode(), mtime=0))


def get_text(store, key: str) -> str:
    return gzip.decompress(store.get(key)).decode()
