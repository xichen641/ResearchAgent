#!/usr/bin/env bash
# Xixi v1 Lab Server Consistent Backup Script
# Captures PostgreSQL 17 custom-format dump (`pg_dump -Fc`) + BlobStore PDFs + SHA-256 manifest.
# Deliberately excludes .env, XIXI_SERVER_TOKEN, and any Codex credentials.
set -euo pipefail

DEST_DIR="${1:?Usage: $0 <backup_destination_dir> [compose_project_name]}"
PROJECT_NAME="${2:-xixi-lab}"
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

mkdir -p "${DEST_DIR}/blobs"
chmod 700 "${DEST_DIR}"

echo "[1/3] Dumping PostgreSQL 17 database '${PG_DB}' (custom format)..."
docker compose "${COMPOSE_ARGS[@]}" exec -T postgres \
  pg_dump -Fc -U "${PG_USER}" "${PG_DB}" > "${DEST_DIR}/xixi.pgdump"

echo "[2/3] Copying immutable SHA-256 BlobStore PDFs (excluding .env and tokens)..."
if [ -d "${DATA_DIR}/blobs" ] && [ -n "$(ls -A "${DATA_DIR}/blobs" 2>/dev/null)" ]; then
  cp -a "${DATA_DIR}/blobs/." "${DEST_DIR}/blobs/"
fi

echo "[3/3] Generating SHA-256 integrity manifest and row counts..."
DUMP_SHA=$(sha256sum "${DEST_DIR}/xixi.pgdump" | awk '{print $1}')
ROW_COUNTS=$(docker compose "${COMPOSE_ARGS[@]}" exec -T postgres \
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

python3 - "${DEST_DIR}" "${DUMP_SHA}" "${ROW_COUNTS}" <<'PY'
import hashlib, json, sys
from pathlib import Path

dest = Path(sys.argv[1])
dump_sha = sys.argv[2]
row_counts = json.loads(sys.argv[3])
blobs = {}
blobs_dir = dest / "blobs"
if blobs_dir.exists():
    for f in sorted(blobs_dir.rglob("*.pdf")):
        rel = f.relative_to(dest).as_posix()
        digest = hashlib.sha256(f.read_bytes()).hexdigest()
        blobs[rel] = {"sha256": digest, "bytes": f.stat().st_size}

manifest = {
    "format": "xixi-v1-backup",
    "dump_file": "xixi.pgdump",
    "dump_sha256": dump_sha,
    "row_counts": row_counts,
    "blob_count": len(blobs),
    "blobs": blobs,
    "credentials_excluded": True,
}
(dest / "manifest.json").write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
print(f"Backup complete: {dest} (blobs={len(blobs)}, rows={row_counts})")
PY
