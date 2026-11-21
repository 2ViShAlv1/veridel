"""INDEPENDENT residual checker. Deliberately shares NO code with the `veridel` package.

It dumps every byte it can reach in every ChaiCart system (Postgres, Mongo, S3, logs, vendors,
backup) as plain text, then brute-force searches for each subject's known identifiers, taken from
the seed manifest. It looks for each phone number in 3 renderings, plus a digits-only scan.

    python -m eval.independent_check u0003 [u0001 ...]   -> JSON report on stdout
"""
from __future__ import annotations

import io
import json
import os
import re
import sys
from pathlib import Path

import boto3
import httpx
import psycopg
from pymongo import MongoClient

DATA = Path(os.environ.get("DATA_DIR", "demo/data"))
PG = os.environ.get("CHAICART_PG_DSN", "postgresql://veridel:veridel@localhost:55432/chaicart")
MONGO = os.environ.get("CHAICART_MONGO_URL", "mongodb://localhost:57017")
S3 = os.environ.get("CHAICART_S3_URL", "http://localhost:58333")
VENDORS = {"crm": (os.environ.get("CRM_URL", "http://localhost:58101"), "contacts"),
           "helpdesk": (os.environ.get("HELPDESK_URL", "http://localhost:58102"), "tickets")}


def dump_all() -> list[tuple[str, str, str]]:
    """(system, location, text) for every record/object/line reachable."""
    out = []
    with psycopg.connect(PG) as c:
        tables = [r[0] for r in c.execute("select tablename from pg_tables where schemaname='public'")]
        for t in tables:
            for row in c.execute(f'select row_to_json(x)::text from "{t}" x'):
                out.append(("postgres", t, row[0]))
    db = MongoClient(MONGO, serverSelectionTimeoutMS=5000)["support"]
    for coll in db.list_collection_names():
        for doc in db[coll].find():
            out.append(("mongo", f"{coll}/{doc['_id']}", json.dumps(doc, default=str, ensure_ascii=False)))
    s3 = boto3.client("s3", endpoint_url=S3, aws_access_key_id="x", aws_secret_access_key="y", region_name="ap-south-1")
    for b in s3.list_buckets().get("Buckets", []):
        for page in s3.get_paginator("list_objects_v2").paginate(Bucket=b["Name"]):
            for o in page.get("Contents", []):
                body = s3.get_object(Bucket=b["Name"], Key=o["Key"])["Body"].read()
                if o["Key"].endswith(".pdf"):
                    from pypdf import PdfReader
                    text = "\n".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(body)).pages)
                else:
                    text = body.decode("utf-8", "replace")
                for i, line in enumerate(text.splitlines() or [text]):
                    out.append(("s3", f"{b['Name']}/{o['Key']}#{i}", line))
    for f in sorted((DATA / "logs").glob("*.log")):
        for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            out.append(("logs", f"{f.name}:{i}", line))
    for name, (url, res) in VENDORS.items():
        for item in httpx.get(f"{url}/{res}", params={"limit": 100000}, timeout=10).json()["data"]:
            out.append((name, item["id"], json.dumps(item, ensure_ascii=False)))
    for f in sorted((DATA / "backup").glob("*.sql")):
        for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            out.append(("backup", f"{f.name}:{i}", line))
    return out


def needles(p: dict) -> list[tuple[str, str]]:
    n = []
    for k in ("email", "upi"):
        if p.get(k):
            n.append((k, p[k].lower()))
    for k in ("pan", "gstin"):
        if p.get(k):
            n.append((k, p[k].upper()))
    for k in ("phone", "alt_phone"):
        if p.get(k):
            n.append((k + "_digits", p[k]))  # matched against digit-only text
    if p.get("aadhaar"):
        n.append(("aadhaar_digits", p["aadhaar"]))
    return n


def check(keys: list[str], dump=None) -> dict:
    m = json.loads((DATA / "manifest.json").read_text())
    people = {p["key"]: p for p in m["people"]}
    dump = dump if dump is not None else dump_all()
    report = {}
    for key in keys:
        p = people[key]
        hits: dict[str, list[str]] = {}
        for system, loc, text in dump:
            low = text.lower()
            digits = re.sub(r"\D", "", text)
            for kind, v in needles(p):
                found = (v in digits) if kind.endswith("_digits") else (v.lower() in low)
                if found:
                    hits.setdefault(system, []).append(f"{loc} [{kind}]")
                    break
        report[key] = {"name": p["name"], "hits": hits, "total": sum(len(v) for v in hits.values())}
    return report


if __name__ == "__main__":
    print(json.dumps(check(sys.argv[1:] or ["u0001", "u0002", "u0003"]), indent=1, ensure_ascii=False))
