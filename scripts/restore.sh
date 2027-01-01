#!/usr/bin/env bash
# Xixi v1 Lab Server Verified Restore Script
# Verifies manifest SHA-256 checksums for pgdump and every PDF blob BEFORE restoring
# into a clean target database, then validates table row counts against manifest.json.
set -euo pipefail

SRC_DIR="${1:?Usage: $0 <backup_source_dir> <target_compose_project> --confirm-data-loss}"
PROJECT_NAME="${2:?Missing target_compose_project}"
CONFIRM="${3:-}"
ENV_FILE="${XIXI_ENV_FILE:-.env}"

COMPOSE_ARGS=(-p "${PROJECT_NAME}" -f infra/compose.yaml)
if [ -f "${ENV_FILE}" ]; then
  COMPOSE_ARGS+=(--env-file "${ENV_FILE}")
  while IFS='=' read -r k v; do
    v="${v%$'\r'}"
    case "$k" in
      POSTGRES_DB) POSTGRES_DB="${POSTGRES_DB:-$v}" ;;
      POSTGRES_USER) POSTGRES_USER="${POSTGRES_USER:-$v}" ;;
      XIXI_HOST_DATA_DIR) XIXI_HOST_DATA_DIR="${XIXI_HOST_DATA_DIR:-$v}" ;;
    esac
  done < <(grep -E '^(POSTGRES_DB|POSTGRES_USER|XIXI_HOST_DATA_DIR)=' "${ENV_FILE}" || true)
fi

DATA_DIR="${XIXI_HOST_DATA_DIR:-./data/xixi-blobs}"
PG_USER="${POSTGRES_USER:-xixi}"
PG_DB="${POSTGRES_DB:-xixi}"

if [ "${CONFIRM}" != "--confirm-data-loss" ]; then
  echo "Refusing restore without explicit --confirm-data-loss flag." >&2
  exit 2
fi

echo "[1/4] Verifying backup manifest.json, dump SHA-256, and all PDF blob hashes..."
python3 - "${SRC_DIR}" <<'PY'
import hashlib, json, sys
from pathlib import Path

src = Path(sys.argv[1])
manifest = json.loads((src / "manifest.json").read_text(encoding="utf-8"))
dump_path = src / manifest["dump_file"]
actual_dump_sha = hashlib.sha256(dump_path.read_bytes()).hexdigest()
if actual_dump_sha != manifest["dump_sha256"]:
    raise SystemExit(f"Dump SHA-256 mismatch: expected {manifest['dump_sha256']}, got {actual_dump_sha}")

for rel, meta in manifest["blobs"].items():
    p = src / rel
    if not p.is_file():
        raise SystemExit(f"Missing blob file in backup: {rel}")
    actual = hashlib.sha256(p.read_bytes()).hexdigest()
    if actual != meta["sha256"]:
        raise SystemExit(f"Blob SHA-256 mismatch for {rel}")
print(f"Verified dump and {len(manifest['blobs'])} PDF blobs successfully.")
PY

echo "[2/4] Stopping API & ingest worker..."
docker compose "${COMPOSE_ARGS[@]}" stop api worker-ingest || true

echo "[3/4] Restoring clean PostgreSQL 17 database and BlobStore..."
docker compose "${COMPOSE_ARGS[@]}" exec -T postgres \
  psql -U "${PG_USER}" -d postgres \
  -c "DROP DATABASE IF EXISTS \"${PG_DB}\" WITH (FORCE);" \
  -c "CREATE DATABASE \"${PG_DB}\";"
docker compose "${COMPOSE_ARGS[@]}" exec -T postgres \
  pg_restore -U "${PG_USER}" -d "${PG_DB}" --no-owner < "${SRC_DIR}/xixi.pgdump"

mkdir -p "${DATA_DIR}/blobs"
if [ -d "${SRC_DIR}/blobs" ] && [ -n "$(ls -A "${SRC_DIR}/blobs" 2>/dev/null)" ]; then
  cp -a "${SRC_DIR}/blobs/." "${DATA_DIR}/blobs/"
fi

echo "[4/4] Verifying restored row counts match manifest.json..."
ACTUAL_COUNTS=$(docker compose "${COMPOSE_ARGS[@]}" exec -T postgres \
  psql -U "${PG_USER}" -d "${PG_DB}" -t -A -c "
    SELECT json_build_object(
      'research_space', (SELECT count(*) FROM research_space),
      'document', (SELECT count(*) FROM document),
      'document_version', (SELECT count(*) FROM document_version),
      'experiment', (SELECT count(*) FROM experiment),
      'experiment_run', (SELECT count(*) FROM experiment_run),
      'experiment_result_revision', (SELECT count(*) FROM experiment_result_revision),
      'research_note_revision', (SELECT count(*) FROM research_note_revision),
      'chat_message', (SELECT count(*) FROM chat_message)
    );")

python3 - "${SRC_DIR}" "${ACTUAL_COUNTS}" <<'PY'
import json, sys
from pathlib import Path
expected = json.loads((Path(sys.argv[1]) / "manifest.json").read_text(encoding="utf-8"))["row_counts"]
actual = json.loads(sys.argv[2])
if expected != actual:
    raise SystemExit(f"Row count mismatch! expected={expected} actual={actual}")
print(f"Verified restored PG17 row counts match manifest: {actual}")
PY

echo "Starting API & ingest worker..."
docker compose "${COMPOSE_ARGS[@]}" up -d api worker-ingest
echo "Restore complete and verified."
