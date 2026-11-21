from __future__ import annotations

import hashlib
import json
from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Iterable, Iterator


class ConnectorError(Exception):
    """Base error."""


class TransientError(ConnectorError):
    """Worth retrying (HTTP 5xx, timeout, connection reset)."""


class ConnectorDown(ConnectorError):
    """System unreachable. The request is paused, not failed."""


class PermanentError(ConnectorError):
    """Retrying won't help (e.g. 4xx other than 404, or an unsupported action)."""


@dataclass
class Record:
    system: str
    container: str                 # table / collection / bucket/key / log file / vendor resource
    locator: dict
    fields: dict[str, Any]         # flattened path -> scalar value
    meta: dict = field(default_factory=dict)

    @property
    def loc_key(self) -> str:
        return locator_key(self.system, self.locator)


@dataclass
class FieldProfile:
    system: str
    container: str
    field: str
    dtype: str
    n: int
    null_ratio: float
    samples: list[str]             # RAW values: never leave the process. Masked before any LLM call.
    distinct_ratio: float = 0.0
    avg_len: float = 0.0


@dataclass
class Receipt:
    system: str
    locator: dict
    action: str
    ok: bool
    detail: str = ""
    vendor_receipt: dict | None = None
    ts: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def to_dict(self) -> dict:
        return asdict(self)


def locator_key(system: str, locator: dict) -> str:
    return system + ":" + json.dumps(locator, sort_keys=True, default=str, ensure_ascii=False)


def canonical_hash(obj: Any) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True, default=str, ensure_ascii=False).encode()).hexdigest()


def flatten(obj: Any, prefix: str = "") -> dict[str, Any]:
    out: dict[str, Any] = {}
    if isinstance(obj, dict):
        for k, v in obj.items():
            out.update(flatten(v, f"{prefix}.{k}" if prefix else str(k)))
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            out.update(flatten(v, f"{prefix}.{i}"))
    else:
        if isinstance(obj, datetime):
            obj = obj.isoformat()
        out[prefix] = obj
    return out


def field_family(path: str) -> str:
    """'messages.3.body' -> 'messages.body' (collapse list indices) for schema profiling."""
    return ".".join(p for p in path.split(".") if not p.isdigit())


def container_family(system: str, container: str) -> str:
    """Group per-object containers: 'kyc/u0001/aadhaar_1.pdf' -> 'kyc/*/aadhaar_*.pdf'; logs -> 'app-*.log'."""
    import re
    if system == "s3":
        container = re.sub(r"/u\d+/", "/*/", container)
        return re.sub(r"_\d+\.(pdf|txt)$", r"_*.\1", container)
    if system == "logs":
        return "app-*.log"
    return container


def profile_records(system: str, recs: Iterable[Record], sample: int = 40) -> list[FieldProfile]:
    """Generic profiler over records: per (container, field family) stats + first N non-null samples."""
    acc: dict[tuple[str, str], dict] = {}
    for r in recs:
        seen = set()
        for path, v in r.fields.items():
            fam = field_family(path)
            a = acc.setdefault((r.container, fam), {"n": 0, "nulls": 0, "vals": [], "types": set(), "distinct": set(), "len": 0})
            if (fam, id(r)) in seen and v is None:
                continue
            seen.add((fam, id(r)))
            a["n"] += 1
            if v is None or v == "":
                a["nulls"] += 1
                continue
            a["types"].add(type(v).__name__)
            sv = str(v)
            a["distinct"].add(sv)
            a["len"] += len(sv)
            if len(a["vals"]) < sample:
                a["vals"].append(sv)
    out = []
    for (container, fam), a in acc.items():
        nn = a["n"] - a["nulls"]
        out.append(FieldProfile(system, container, fam, "/".join(sorted(a["types"])) or "null", a["n"],
                                a["nulls"] / a["n"] if a["n"] else 1.0, a["vals"],
                                len(a["distinct"]) / nn if nn else 0.0, a["len"] / nn if nn else 0.0))
    return out


class Connector(ABC):
    system: str = ""
    kind: str = ""                         # database | object_store | logs | vendor | backup
    capabilities: frozenset[str] = frozenset()  # delete / anonymise / rewrite / redact / immutable

    @abstractmethod
    def ping(self) -> None: ...

    @abstractmethod
    def records(self) -> Iterator[Record]: ...

    def profile(self, sample: int = 40) -> list[FieldProfile]:
        return profile_records(self.system, self.records(), sample)

    def find(self, identifiers: dict[str, set[str]]) -> Iterator[Record]:
        """Candidate records for these identifiers. Default: all records (the caller matches).
        Vendors override this with their search API, because you can't list a whole SaaS tenant."""
        return self.records()

    @abstractmethod
    def get(self, locator: dict) -> Record | None: ...

    @abstractmethod
    def apply(self, action: str, locator: dict, fields: list[str] | None = None, context: dict | None = None) -> Receipt:
        """Execute one plan step. MUST be idempotent: re-applying a finished step is a no-op that still succeeds."""
