#!/usr/bin/env bash
# Starts every ChaiCart system and Veridel inside one container (public demo). All bound to 127.0.0.1 except the app.
set -euo pipefail
D=$HOME/run; mkdir -p "$D" "$DATA_DIR/vendors"
PG=$(ls -d /usr/lib/postgresql/*/bin | tail -1)
log() { echo "[start] $*"; }
wait_for() { for _ in $(seq 1 120); do if eval "$2" >/dev/null 2>&1; then log "$1 up"; return 0; fi; sleep 1; done; log "$1 FAILED"; exit 1; }

# Postgres
if [ ! -d "$D/pg" ]; then
  echo veridel > "$D/pgpass"
  "$PG/initdb" -D "$D/pg" -U veridel --pwfile="$D/pgpass" -A scram-sha-256 -E UTF8 --locale=C.UTF-8 >/dev/null
fi
"$PG/pg_ctl" -D "$D/pg" -l "$D/pg.log" -o "-c listen_addresses=127.0.0.1 -p 5432 -k /tmp" start >/dev/null
wait_for postgres "PGPASSWORD=veridel $PG/psql -h 127.0.0.1 -U veridel -d postgres -c 'select 1'"
for db in veridel chaicart; do
  PGPASSWORD=veridel "$PG/psql" -h 127.0.0.1 -U veridel -d postgres -tc "select 1 from pg_database where datname='$db'" | grep -q 1 \
    || PGPASSWORD=veridel "$PG/psql" -h 127.0.0.1 -U veridel -d postgres -c "create database $db" >/dev/null
done

# MongoDB, S3 (SeaweedFS), Mailpit
mkdir -p "$D/mongo" "$D/s3"
mongod --dbpath "$D/mongo" --bind_ip 127.0.0.1 --port 27017 --quiet --logpath "$D/mongo.log" --fork >/dev/null
weed server -ip=127.0.0.1 -ip.bind=127.0.0.1 -dir="$D/s3" -s3 -s3.port=8333 -master.volumeSizeLimitMB=64 -volume.max=8 >"$D/weed.log" 2>&1 &
mailpit --listen 127.0.0.1:8025 --smtp 127.0.0.1:1025 --webroot /mailbox/ >"$D/mailpit.log" 2>&1 &

# Mock vendors (the helpdesk fails twice per record on purpose, then succeeds)
VENDOR_NAME=crm RESOURCE=contacts STATE_FILE="$DATA_DIR/vendors/crm.json" FLAKY_MODE=off \
  uvicorn demo.vendors.app:app --host 127.0.0.1 --port 58101 --log-level warning >"$D/crm.log" 2>&1 &
VENDOR_NAME=helpdesk RESOURCE=tickets STATE_FILE="$DATA_DIR/vendors/helpdesk.json" FLAKY_MODE=first_n:2 \
  uvicorn demo.vendors.app:app --host 127.0.0.1 --port 58102 --log-level warning >"$D/helpdesk.log" 2>&1 &

wait_for mongo "python -c \"import pymongo; pymongo.MongoClient('$CHAICART_MONGO_URL', serverSelectionTimeoutMS=1000).admin.command('ping')\""
wait_for s3 "curl -sf -o /dev/null http://127.0.0.1:8333/ || curl -s -o /dev/null -w '%{http_code}' http://127.0.0.1:8333/ | grep -qE '^(2|4)'"
wait_for crm "curl -sf http://127.0.0.1:58101/healthz"
wait_for helpdesk "curl -sf http://127.0.0.1:58102/healthz"

# A fresh salt per container start; fresh synthetic data on every boot.
export VERIDEL_HASH_SALT=${VERIDEL_HASH_SALT:-$(python -c 'import secrets; print(secrets.token_hex(32))')}
python -m veridel.cli init-db --drop
python -m demo.seed.generate
# Seeding resets the vendor mocks; re-arm the helpdesk's deliberate failures (500, then a timeout, then success).
curl -sf -X POST http://127.0.0.1:58102/admin/config -H 'content-type: application/json' -d '{"mode":"first_n:2"}' >/dev/null

log "Veridel on :7860"
exec uvicorn veridel.api.main:app --host 0.0.0.0 --port 7860 --proxy-headers --forwarded-allow-ips='*'
