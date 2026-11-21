"""Connectors for MongoDB, S3-compatible storage, log files, HTTP SaaS vendors and immutable backups."""
from __future__ import annotations

import csv
import io
import re
from pathlib import Path
from typing import Iterator

import boto3
import httpx
from botocore.config import Config as BotoConfig
from botocore.exceptions import BotoCoreError, ClientError, EndpointConnectionError
from pymongo import MongoClient
from pymongo.errors import PyMongoError, ServerSelectionTimeoutError

from .base import Connector, ConnectorDown, PermanentError, Receipt, Record, TransientError, flatten


# ------------------------------------------------------------------ MongoDB
class MongoConnector(Connector):
    kind = "database"
    capabilities = frozenset({"delete", "anonymise"})

    def __init__(self, url: str, db: str = "support", system: str = "mongo"):
        self.url, self.dbname, self.system = url, db, system

    def _db(self):
        return MongoClient(self.url, serverSelectionTimeoutMS=4000)[self.dbname]

    def ping(self) -> None:
        try:
            self._db().command("ping")
        except ServerSelectionTimeoutError as e:
            raise ConnectorDown("mongo unreachable") from e

    def _rec(self, coll: str, doc: dict) -> Record:
        _id = doc.pop("_id")
        return Record(self.system, coll, {"collection": coll, "_id": str(_id)}, flatten(doc))

    def records(self) -> Iterator[Record]:
        try:
            db = self._db()
            for coll in sorted(db.list_collection_names()):
                for doc in db[coll].find():
                    yield self._rec(coll, doc)
        except ServerSelectionTimeoutError as e:
            raise ConnectorDown("mongo unreachable") from e

    def get(self, locator):
        doc = self._db()[locator["collection"]].find_one({"_id": locator["_id"]})
        return self._rec(locator["collection"], doc) if doc else None

    def apply(self, action, locator, fields=None, context=None) -> Receipt:
        try:
            coll = self._db()[locator["collection"]]
            if action == "delete":
                r = coll.delete_one({"_id": locator["_id"]})
                return Receipt(self.system, locator, action, True, "deleted" if r.deleted_count else "already absent (idempotent no-op)")
            if action == "anonymise":
                r = coll.update_one({"_id": locator["_id"]}, {"$set": {f: "[erased]" for f in fields or []}})
                return Receipt(self.system, locator, action, True, f"erased {len(fields or [])} field(s)" if r.matched_count else "absent")
        except ServerSelectionTimeoutError as e:
            raise ConnectorDown("mongo unreachable") from e
        except PyMongoError as e:
            raise TransientError(str(e)) from e
        raise PermanentError(f"mongo cannot {action}")


# ------------------------------------------------------------------ S3-compatible object storage
class S3Connector(Connector):
    """Text/PDF objects are one record each. CSV exports are one record per row, and erasing
    rewrites the object without the subject's rows."""
    kind = "object_store"
    capabilities = frozenset({"delete", "rewrite"})

    def __init__(self, endpoint: str, key: str, secret: str, buckets: tuple[str, ...], system: str = "s3"):
        self.system, self.buckets = system, buckets
        self.s3 = boto3.client("s3", endpoint_url=endpoint, aws_access_key_id=key, aws_secret_access_key=secret,
                               region_name="ap-south-1",
                               config=BotoConfig(connect_timeout=4, read_timeout=15, retries={"max_attempts": 1}))

    def _call(self, fn, *a, **kw):
        try:
            return fn(*a, **kw)
        except EndpointConnectionError as e:
            raise ConnectorDown("s3 unreachable") from e
        except (BotoCoreError, ClientError) as e:
            raise TransientError(str(e)) from e

    def ping(self) -> None:
        self._call(self.s3.list_buckets)

    def _existing_buckets(self) -> list[str]:
        names = {b["Name"] for b in self._call(self.s3.list_buckets).get("Buckets", [])}
        return [b for b in self.buckets if b in names]

    def _keys(self, bucket: str) -> Iterator[str]:
        for page in self.s3.get_paginator("list_objects_v2").paginate(Bucket=bucket):
            for obj in page.get("Contents", []):
                yield obj["Key"]

    def _read(self, bucket: str, key: str) -> bytes | None:
        try:
            return self.s3.get_object(Bucket=bucket, Key=key)["Body"].read()
        except ClientError as e:
            if e.response["Error"]["Code"] in ("NoSuchKey", "404"):
                return None
            raise TransientError(str(e)) from e
        except EndpointConnectionError as e:
            raise ConnectorDown("s3 unreachable") from e

    @staticmethod
    def _text(key: str, body: bytes) -> str:
        if key.endswith(".pdf"):
            from pypdf import PdfReader
            return "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(body)).pages)
        return body.decode("utf-8", errors="replace")

    def _object_records(self, bucket: str, key: str, body: bytes) -> list[Record]:
        container = f"{bucket}/{key}"
        if key.endswith(".csv"):
            rows = list(csv.DictReader(io.StringIO(body.decode("utf-8"))))
            if not rows:
                return []
            first = next(iter(rows[0]))
            return [Record(self.system, container, {"bucket": bucket, "key": key, "row": r[first]}, dict(r))
                    for r in rows]
        return [Record(self.system, container, {"bucket": bucket, "key": key}, {"content": self._text(key, body)})]

    def records(self) -> Iterator[Record]:
        for b in self._existing_buckets():
            for k in self._keys(b):
                body = self._read(b, k)
                if body is not None:
                    yield from self._object_records(b, k, body)

    def profile(self, sample: int = 40):
        # Group per-object containers by prefix so "kyc/u0001/..." and "kyc/u0002/..." profile together.
        from .base import container_family, profile_records
        recs = []
        for r in self.records():
            r.container = container_family(self.system, r.container)
            recs.append(r)
        return profile_records(self.system, recs, sample)

    def get(self, locator):
        body = self._read(locator["bucket"], locator["key"])
        if body is None:
            return None
        for r in self._object_records(locator["bucket"], locator["key"], body):
            if r.locator == locator:
                return r
        return None

    def apply(self, action, locator, fields=None, context=None) -> Receipt:
        b, k = locator["bucket"], locator["key"]
        if action == "delete":
            existed = self._read(b, k) is not None
            self._call(self.s3.delete_object, Bucket=b, Key=k)
            return Receipt(self.system, locator, action, True, "object deleted" if existed else "already absent (idempotent no-op)")
        if action == "rewrite":  # drop one CSV row
            body = self._read(b, k)
            if body is None:
                return Receipt(self.system, locator, action, True, "object absent")
            reader = csv.DictReader(io.StringIO(body.decode("utf-8")))
            first = reader.fieldnames[0]
            rows = list(reader)
            keep = [r for r in rows if r[first] != locator["row"]]
            if len(keep) == len(rows):
                return Receipt(self.system, locator, action, True, "row already absent (idempotent no-op)")
            out = io.StringIO()
            w = csv.DictWriter(out, fieldnames=reader.fieldnames, lineterminator="\n")
            w.writeheader()
            w.writerows(keep)
            self._call(self.s3.put_object, Bucket=b, Key=k, Body=out.getvalue().encode(), ContentType="text/csv")
            return Receipt(self.system, locator, action, True, f"rewrote object without 1 row ({len(keep)} rows remain)")
        raise PermanentError(f"s3 cannot {action}")


# ------------------------------------------------------------------ Application log files
_LOG_DATE = re.compile(r"(\d{4}-\d{2}-\d{2})")


class LogFileConnector(Connector):
    """Each line is a record. Erasing *redacts* the line in place so line numbers stay stable."""
    kind = "logs"
    capabilities = frozenset({"redact"})
    REDACTED = "[line erased by Veridel: personal data removed]"

    def __init__(self, log_dir: Path, system: str = "logs"):
        self.dir, self.system = Path(log_dir), system

    def ping(self) -> None:
        if not self.dir.is_dir():
            raise ConnectorDown(f"log dir missing: {self.dir}")

    def _file_records(self, f: Path) -> list[Record]:
        m = _LOG_DATE.search(f.name)
        return [Record(self.system, f.name, {"file": f.name, "line": i}, {"line": text},
                       {"date": m.group(1) if m else None})
                for i, text in enumerate(f.read_text(encoding="utf-8").splitlines(), start=1)]

    def records(self) -> Iterator[Record]:
        self.ping()
        for f in sorted(self.dir.glob("*.log")):
            yield from self._file_records(f)

    def profile(self, sample: int = 40):
        from .base import profile_records
        recs = list(self.records())
        for r in recs:
            r.container = "app-*.log"
        return profile_records(self.system, recs, sample)

    def get(self, locator):
        f = self.dir / locator["file"]
        if not f.exists():
            return None
        recs = self._file_records(f)
        i = locator["line"] - 1
        return recs[i] if 0 <= i < len(recs) else None

    def apply(self, action, locator, fields=None, context=None) -> Receipt:
        if action != "redact":
            raise PermanentError(f"logs cannot {action}")
        f = self.dir / locator["file"]
        lines = f.read_text(encoding="utf-8").splitlines()
        i = locator["line"] - 1
        if lines[i] == self.REDACTED:
            return Receipt(self.system, locator, action, True, "already redacted (idempotent no-op)")
        lines[i] = self.REDACTED
        tmp = f.with_suffix(".tmp")
        tmp.write_text("\n".join(lines) + "\n", encoding="utf-8")
        tmp.replace(f)  # atomic swap
        return Receipt(self.system, locator, action, True, "line redacted")


# ------------------------------------------------------------------ SaaS vendors (Data Processors)
class HttpVendorConnector(Connector):
    """A generic REST vendor with list, search and delete. (The demo vendors are MOCKS.)"""
    kind = "vendor"
    capabilities = frozenset({"delete"})

    def __init__(self, system: str, base_url: str, resource: str, timeout: float = 4.0):
        self.system, self.base, self.resource, self.timeout = system, base_url.rstrip("/"), resource, timeout

    def _req(self, method: str, path: str, **kw) -> httpx.Response:
        try:
            r = httpx.request(method, f"{self.base}{path}", timeout=self.timeout, **kw)
        except httpx.ConnectError as e:
            raise ConnectorDown(f"{self.system} unreachable") from e
        except httpx.TimeoutException as e:
            raise TransientError(f"{self.system} timeout after {self.timeout}s") from e
        if r.status_code >= 500:
            raise TransientError(f"{self.system} HTTP {r.status_code}")
        return r

    def ping(self) -> None:
        self._req("GET", "/healthz").raise_for_status()

    def _rec(self, item: dict) -> Record:
        item = dict(item)
        rid = item.pop("id")
        return Record(self.system, self.resource, {"vendor": self.system, "id": rid}, flatten(item))

    def records(self) -> Iterator[Record]:
        r = self._req("GET", f"/{self.resource}", params={"limit": 100000})
        for item in r.json()["data"]:
            yield self._rec(item)

    def find(self, identifiers):
        seen = set()
        for kind, values in identifiers.items():
            if kind not in ("EMAIL", "PHONE", "UPI"):
                continue
            for v in values:
                for item in self._req("GET", f"/{self.resource}", params={"q": v}).json()["data"]:
                    if item["id"] not in seen:
                        seen.add(item["id"])
                        yield self._rec(item)

    def profile(self, sample: int = 40):
        from .base import profile_records
        r = self._req("GET", f"/{self.resource}", params={"limit": sample})
        return profile_records(self.system, [self._rec(i) for i in r.json()["data"]], sample)

    def get(self, locator):
        r = self._req("GET", f"/{self.resource}/{locator['id']}")
        return self._rec(r.json()) if r.status_code == 200 else None

    def apply(self, action, locator, fields=None, context=None) -> Receipt:
        if action != "delete":
            raise PermanentError(f"{self.system} supports delete only")
        r = self._req("DELETE", f"/{self.resource}/{locator['id']}")
        if r.status_code == 404:
            return Receipt(self.system, locator, action, True, "not found at vendor (treated as deleted)")
        if r.status_code >= 400:
            raise PermanentError(f"{self.system} HTTP {r.status_code}")
        body = r.json()
        return Receipt(self.system, locator, action, True,
                       "already deleted (vendor returned original receipt)" if body.get("already_deleted") else "deleted by vendor",
                       vendor_receipt={k: body[k] for k in ("receipt_id", "deleted_at") if k in body})


# ------------------------------------------------------------------ Immutable backups
class BackupConnector(Connector):
    """Backups can't be edited in place (capability: immutable). Veridel records a suppression
    instead: the subject's hashed identifiers are re-applied as deletions if this backup is ever restored."""
    kind = "backup"
    capabilities = frozenset({"immutable", "suppress"})

    def __init__(self, backup_dir: Path, system: str = "backup"):
        self.dir, self.system = Path(backup_dir), system

    def ping(self) -> None:
        if not self.dir.is_dir():
            raise ConnectorDown(f"backup dir missing: {self.dir}")

    def records(self) -> Iterator[Record]:
        self.ping()
        for f in sorted(self.dir.glob("*.sql")):
            for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), start=1):
                if line.startswith("INSERT"):
                    # One finding per backup FILE (it is suppressed as a whole), lines are just evidence.
                    yield Record(self.system, f.name, {"file": f.name}, {"line": line}, {"line_no": i})

    def profile(self, sample: int = 40):
        return []  # a backup is a copy of the primary; profiling it again adds nothing

    def get(self, locator):
        for r in self.records():
            if r.locator == locator:
                return r
        return None

    def apply(self, action, locator, fields=None, context=None) -> Receipt:
        if action != "suppress":
            raise PermanentError("backup is immutable: only 'suppress' is possible")
        return Receipt(self.system, {"file": locator["file"]}, action, True,
                       "suppression recorded; expires with backup rotation")
