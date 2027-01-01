#!/usr/bin/env bash
# Xixi v1 Lab Server Idempotent Deployment Script
# Usage: ./scripts/deploy-local.sh <prod|dev> <40-char-commit-sha>
# Never overwrites .env, data/, or backups/.
set -euo pipefail

ENV_NAME="${1:?Usage: $0 <prod|dev> <40-char-commit-sha>}"
TARGET_SHA="${2:?Missing 40-char git commit SHA}"

case "${ENV_NAME}" in
  prod)
    PROJECT_NAME="xixi-lab"
    DEFAULT_PORT="8000"
    ;;
  dev)
    PROJECT_NAME="xixi-dev"
    DEFAULT_PORT="8001"
    ;;
  *)
    echo "Unsupported environment '${ENV_NAME}' (expected 'prod' or 'dev')." >&2
    exit 2
    ;;
esac

if [[ ! "${TARGET_SHA}" =~ ^[0-9a-f]{40}$ ]]; then
  echo "Invalid commit SHA: '${TARGET_SHA}' (expected 40 lowercase hex chars)." >&2
  exit 2
fi

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "${REPO_DIR}"

if [ ! -f .env ]; then
  echo "Missing ${REPO_DIR}/.env; refusing to deploy." >&2
  exit 1
fi

BUNDLE_FILE="$(mktemp "/tmp/xixi-deploy-bundle-${ENV_NAME}.XXXXXX")"
trap 'rm -f "${BUNDLE_FILE}"' EXIT
if [ ! -t 0 ]; then
  cat > "${BUNDLE_FILE}"
  exec </dev/null
fi

LOCK_FILE="/tmp/xixi-deploy-${ENV_NAME}.lock"
exec 9>"${LOCK_FILE}"
echo "[deploy:${ENV_NAME}] Acquiring deployment lock ${LOCK_FILE}..."
flock -w 180 9

API_PORT="$(grep -E '^XIXI_API_PORT=' .env | tail -n 1 | cut -d= -f2 | tr -d '\r' || true)"
API_PORT="${API_PORT:-${DEFAULT_PORT}}"
PG_USER="$(grep -E '^POSTGRES_USER=' .env | tail -n 1 | cut -d= -f2 | tr -d '\r' || true)"
PG_USER="${PG_USER:-xixi}"
PG_DB="$(grep -E '^POSTGRES_DB=' .env | tail -n 1 | cut -d= -f2 | tr -d '\r' || true)"
PG_DB="${PG_DB:-xixi}"
SHORT_SHA="${TARGET_SHA:0:12}"

echo "[deploy:${ENV_NAME}] Target dir=${REPO_DIR} project=${PROJECT_NAME} port=${API_PORT} sha=${SHORT_SHA}"

echo "[1/5] Pre-deploy backup check..."
PG_CONTAINER_ID="$(docker compose -p "${PROJECT_NAME}" -f infra/compose.yaml --env-file .env ps -q postgres 2>/dev/null || true)"
if [ -n "${PG_CONTAINER_ID}" ]; then
  HAS_SCHEMA="$(docker compose -p "${PROJECT_NAME}" -f infra/compose.yaml --env-file .env exec -T postgres \
    psql -U "${PG_USER}" -d "${PG_DB}" -t -A -c "SELECT to_regclass('public.research_space') IS NOT NULL;" 2>/dev/null || echo "f")"
  if [ "${HAS_SCHEMA}" = "t" ]; then
    BACKUP_DIR="${REPO_DIR}/backups/pre-deploy-$(date +%Y%m%d-%H%M%S)-${SHORT_SHA}"
    mkdir -p "${REPO_DIR}/backups"
    chmod 700 "${REPO_DIR}/backups"
    bash "${REPO_DIR}/scripts/backup.sh" "${BACKUP_DIR}" "${PROJECT_NAME}"
    # Retain only the newest 10 pre-deploy backups to keep NVMe tidy
    mapfile -t OLD_BACKUPS < <(ls -1dt "${REPO_DIR}"/backups/pre-deploy-* 2>/dev/null | tail -n +11 || true)
    if [ "${#OLD_BACKUPS[@]}" -gt 0 ]; then
      rm -rf -- "${OLD_BACKUPS[@]}"
    fi
  else
    echo "Database schema not initialized yet; skipping pre-deploy backup."
  fi
else
  echo "PostgreSQL container not running yet; skipping pre-deploy backup."
fi

echo "[2/5] Fetching exact commit ${TARGET_SHA}..."
if [ -s "${BUNDLE_FILE}" ]; then
  echo "Received git bundle over SSH stdin ($(wc -c < "${BUNDLE_FILE}") bytes); verifying..."
  git bundle verify "${BUNDLE_FILE}" >/dev/null
  git fetch "${BUNDLE_FILE}" HEAD
  BUNDLE_HEAD="$(git rev-parse FETCH_HEAD)"
  if [ "${BUNDLE_HEAD}" != "${TARGET_SHA}" ]; then
    echo "ERROR: Bundle HEAD ${BUNDLE_HEAD} does not match expected ${TARGET_SHA}." >&2
    exit 1
  fi
elif ! git cat-file -e "${TARGET_SHA}^{commit}" 2>/dev/null; then
  FETCH_OK=0
  for attempt in 1 2 3; do
    echo "Git fetch attempt ${attempt}/3..."
    if GIT_TERMINAL_PROMPT=0 GIT_HTTP_LOW_SPEED_LIMIT=1000 GIT_HTTP_LOW_SPEED_TIME=20 \
      timeout 45 git fetch --prune origin; then
      if git cat-file -e "${TARGET_SHA}^{commit}" 2>/dev/null; then
        FETCH_OK=1
        break
      fi
    fi
    if GIT_TERMINAL_PROMPT=0 GIT_HTTP_LOW_SPEED_LIMIT=1000 GIT_HTTP_LOW_SPEED_TIME=20 \
      timeout 45 git fetch origin "${TARGET_SHA}"; then
      if git cat-file -e "${TARGET_SHA}^{commit}" 2>/dev/null; then
        FETCH_OK=1
        break
      fi
    fi
    sleep 3
  done
  if [ "${FETCH_OK}" -ne 1 ]; then
    echo "ERROR: Failed to fetch commit ${TARGET_SHA} from origin after 3 attempts." >&2
    exit 1
  fi
else
  echo "Commit ${SHORT_SHA} already present locally; skipping network fetch."
fi
git checkout --force "${TARGET_SHA}"
chmod +x scripts/backup.sh scripts/restore.sh scripts/deploy-local.sh

echo "[3/5] Building backend image..."
docker compose -p "${PROJECT_NAME}" -f infra/compose.yaml --env-file .env build api

echo "[4/5] Running migrations and updating containers..."
docker compose -p "${PROJECT_NAME}" -f infra/compose.yaml --env-file .env up -d

echo "[5/5] Verifying live health at http://127.0.0.1:${API_PORT}/health ..."
HEALTH_OK=0
for i in $(seq 1 30); do
  if BODY="$(curl -fsS --max-time 3 "http://127.0.0.1:${API_PORT}/health" 2>/dev/null)"; then
    if [[ "${BODY}" == *'"status":"ok"'* ]]; then
      echo "Health check passed on attempt ${i}: ${BODY}"
      HEALTH_OK=1
      break
    fi
  fi
  sleep 2
done

if [ "${HEALTH_OK}" -ne 1 ]; then
  echo "ERROR: Health check failed for ${ENV_NAME} on 127.0.0.1:${API_PORT}" >&2
  docker compose -p "${PROJECT_NAME}" -f infra/compose.yaml --env-file .env ps -a >&2 || true
  docker compose -p "${PROJECT_NAME}" -f infra/compose.yaml --env-file .env logs --tail=40 migrate api worker-ingest >&2 || true
  exit 1
fi

docker compose -p "${PROJECT_NAME}" -f infra/compose.yaml --env-file .env ps -a
echo "[deploy:${ENV_NAME}] Deployed ${SHORT_SHA} successfully."
