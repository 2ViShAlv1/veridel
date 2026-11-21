"""Seed the ChaiCart demo company with SYNTHETIC data and write the ground-truth manifest.

    python -m demo.seed.generate            # uses env vars (see .env.example)

Idempotent: every run drops and recreates all demo data, so the eval can re-seed
between runs.
"""
from __future__ import annotations

import io
import json
import os
import time
from datetime import datetime
from pathlib import Path

import boto3
import httpx
import psycopg
from psycopg.types.json import Jsonb
from pymongo import MongoClient

from .world import World, build_world

DDL = """
DROP TABLE IF EXISTS invoices, orders, addresses, legacy_customers, users, products CASCADE;
CREATE TABLE users (
  id INTEGER PRIMARY KEY, full_name TEXT NOT NULL, email TEXT UNIQUE, phone TEXT,
  created_at TIMESTAMPTZ, last_login_at TIMESTAMPTZ, marketing_opt_in BOOLEAN DEFAULT false);
CREATE TABLE addresses (
  id INTEGER PRIMARY KEY, user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
  line1 TEXT, line2 TEXT, city TEXT, state TEXT, pincode TEXT, phone TEXT);
CREATE TABLE orders (
  id INTEGER PRIMARY KEY, user_id INTEGER REFERENCES users(id) ON DELETE SET NULL, order_no TEXT UNIQUE,
  placed_at TIMESTAMPTZ, status TEXT, total_inr INTEGER, upi_id TEXT, awb_no TEXT,
  shipping_address_id INTEGER, meta JSONB);
CREATE TABLE invoices (
  id INTEGER PRIMARY KEY, order_id INTEGER REFERENCES orders(id), invoice_no TEXT UNIQUE,
  billing_name TEXT, billing_address TEXT, gstin TEXT, amount_inr INTEGER, issued_at TIMESTAMPTZ);
-- Imported from the old Shopify store in 2023. Nobody remembers what every column means.
CREATE TABLE legacy_customers (
  ref_no TEXT PRIMARY KEY, cust_name TEXT, contact TEXT, meta JSONB, notes TEXT, migrated_at TIMESTAMPTZ);
CREATE TABLE products (sku TEXT PRIMARY KEY, name TEXT, price_inr INTEGER);
"""


def env(name: str, default: str) -> str:
    return os.environ.get(name, default)


def _sql_literal(v) -> str:
    if v is None:
        return "NULL"
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    if isinstance(v, (dict, list)):
        v = json.dumps(v, ensure_ascii=False)
    if isinstance(v, datetime):
        v = v.isoformat()
    return "'" + str(v).replace("'", "''") + "'"


def write_postgres(w: World, dsn: str) -> None:
    order = ["products", "users", "addresses", "orders", "invoices", "legacy_customers"]
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute(DDL)
        for table in order:
            rows = w.pg[table]
            if not rows:
                continue
            cols = list(rows[0])
            sql = f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join(['%s'] * len(cols))})"
            with conn.cursor() as cur:
                cur.executemany(sql, [[Jsonb(r[c]) if isinstance(r[c], dict) else r[c] for c in cols] for r in rows])


def write_backup(w: World, path: Path) -> None:
    """A logical SQL backup taken 'last night'. Immutable: Veridel can't edit it in place."""
    path.parent.mkdir(parents=True, exist_ok=True)
    out = io.StringIO()
    out.write("-- ChaiCart nightly logical backup, 2026-11-20 02:00 IST (SYNTHETIC DATA)\n")
    for table in ["products", "users", "addresses", "orders", "invoices", "legacy_customers"]:
        for r in w.pg[table]:
            cols = ", ".join(r)
            vals = ", ".join(_sql_literal(v) for v in r.values())
            out.write(f"INSERT INTO {table} ({cols}) VALUES ({vals});\n")
    path.write_text(out.getvalue(), encoding="utf-8")
    path.chmod(0o444)


def write_mongo(w: World, url: str) -> None:
    db = MongoClient(url, serverSelectionTimeoutMS=10000)["support"]
    for coll, docs in w.mongo.items():
        db[coll].drop()
        if docs:
            db[coll].insert_many(docs)


def s3_client(endpoint: str):
    return boto3.client("s3", endpoint_url=endpoint, aws_access_key_id=env("S3_ACCESS_KEY", "veridel"),
                        aws_secret_access_key=env("S3_SECRET_KEY", "veridel-secret"), region_name="ap-south-1")


def write_s3(w: World, endpoint: str) -> None:
    from weasyprint import HTML

    s3 = s3_client(endpoint)
    buckets = {k.split("/", 1)[0] for k in list(w.s3) + list(w.s3_pdf)}
    existing = {b["Name"] for b in s3.list_buckets().get("Buckets", [])}
    for b in buckets:
        if b in existing:
            for page in s3.get_paginator("list_objects_v2").paginate(Bucket=b):
                for obj in page.get("Contents", []):
                    s3.delete_object(Bucket=b, Key=obj["Key"])
        else:
            s3.create_bucket(Bucket=b)
    for full, content in w.s3.items():
        b, k = full.split("/", 1)
        s3.put_object(Bucket=b, Key=k, Body=content.encode("utf-8"), ContentType="text/plain")
    for full, html in w.s3_pdf.items():
        b, k = full.split("/", 1)
        pdf = HTML(string=f"<html><body style='font-family:sans-serif'>{html}</body></html>").write_pdf()
        s3.put_object(Bucket=b, Key=k, Body=pdf, ContentType="application/pdf")


def write_logs(w: World, log_dir: Path) -> None:
    log_dir.mkdir(parents=True, exist_ok=True)
    for f in log_dir.glob("app-*.log"):
        f.unlink()
    for name, lines in w.logs.items():
        (log_dir / name).write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_vendors(w: World, crm_url: str, helpdesk_url: str) -> None:
    for url, records in [(crm_url, w.crm), (helpdesk_url, w.helpdesk)]:
        r = httpx.post(f"{url}/admin/reset", json={"records": records}, timeout=30)
        r.raise_for_status()


def wait_for(fn, what: str, tries: int = 60) -> None:
    for i in range(tries):
        try:
            fn()
            return
        except Exception as e:  # noqa: BLE001 - startup probing
            if i == tries - 1:
                raise RuntimeError(f"{what} not reachable: {e}") from e
            time.sleep(2)


def main() -> None:
    seed = int(env("SEED", "42"))
    n = int(env("N_USERS", "200"))
    data_dir = Path(env("DATA_DIR", "demo/data"))
    pg_dsn = env("CHAICART_PG_DSN", "postgresql://veridel:veridel@localhost:55432/chaicart")
    mongo_url = env("CHAICART_MONGO_URL", "mongodb://localhost:57017")
    s3_url = env("CHAICART_S3_URL", "http://localhost:58333")
    crm_url = env("CRM_URL", "http://localhost:58101")
    hd_url = env("HELPDESK_URL", "http://localhost:58102")

    t0 = time.time()
    w = build_world(seed, n)
    wait_for(lambda: psycopg.connect(pg_dsn).close(), "postgres")
    write_postgres(w, pg_dsn)
    wait_for(lambda: MongoClient(mongo_url, serverSelectionTimeoutMS=2000).admin.command("ping"), "mongo")
    write_mongo(w, mongo_url)
    wait_for(lambda: s3_client(s3_url).list_buckets(), "s3")
    write_s3(w, s3_url)
    write_logs(w, data_dir / "logs")
    wait_for(lambda: httpx.get(f"{crm_url}/healthz", timeout=2).raise_for_status(), "crm")
    wait_for(lambda: httpx.get(f"{hd_url}/healthz", timeout=2).raise_for_status(), "helpdesk")
    write_vendors(w, crm_url, hd_url)
    backup = data_dir / "backup" / "chaicart-backup-2026-11-20.sql"
    if backup.exists():
        backup.chmod(0o644)
    write_backup(w, backup)

    manifest = {"seed": seed, "n_users": n, "subjects": w.subjects,
                "people": [{"key": p.key, "id": p.id, "name": p.name, "email": p.email, "phone": p.phone,
                            "alt_phone": p.alt_phone, "upi": p.upi, "pan": p.pan, "aadhaar": p.aadhaar,
                            "gstin": p.gstin, "dob": p.dob, "name_dev": p.name_dev, "city": p.city,
                            "line1": p.line1, "pincode": p.pincode,
                            "last_login_at": p.last_login_at.isoformat()} for p in w.people],
                "locations": w.manifest, "schema_truth": w.schema_truth}
    (data_dir / "manifest.json").write_text(json.dumps(manifest, indent=1, ensure_ascii=False), encoding="utf-8")
    print(f"seeded {len(w.people)} synthetic people, {len(w.manifest)} planted locations "
          f"in {time.time() - t0:.1f}s -> {data_dir / 'manifest.json'}")


if __name__ == "__main__":
    main()
