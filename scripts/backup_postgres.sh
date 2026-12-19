#!/usr/bin/env bash
# Encrypted PostgreSQL 16 backup script (T-07.2, NFR-006, TR-05).
# Requires: POSTGRES_HOST, POSTGRES_DB, POSTGRES_USER, BACKUP_DIR, BACKUP_ENC_PASSPHRASE_FILE
set -euo pipefail

BACKUP_DIR="${BACKUP_DIR:?BACKUP_DIR must be set}"
PASSPHRASE_FILE="${BACKUP_ENC_PASSPHRASE_FILE:?BACKUP_ENC_PASSPHRASE_FILE must be set}"
PG_HOST="${POSTGRES_HOST:-127.0.0.1}"
PG_PORT="${POSTGRES_PORT:-5432}"
PG_DB="${POSTGRES_DB:-bi_bot}"
PG_USER="${POSTGRES_USER:-bi_bot_user}"
RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-14}"

if [[ ! -r "${PASSPHRASE_FILE}" ]]; then
  echo "ERROR: Passphrase file is missing or unreadable: ${PASSPHRASE_FILE}" >&2
  exit 1
fi

mkdir -p "${BACKUP_DIR}"
chmod 700 "${BACKUP_DIR}"

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
OUT_FILE="${BACKUP_DIR}/${PG_DB}_${STAMP}.dump.enc"

pg_dump \
  --host="${PG_HOST}" \
  --port="${PG_PORT}" \
  --username="${PG_USER}" \
  --format=custom \
  --no-owner \
  --no-privileges \
  "${PG_DB}" \
| openssl enc -aes-256-cbc -pbkdf2 -iter 200000 -salt -pass "file:${PASSPHRASE_FILE}" \
  -out "${OUT_FILE}"

chmod 600 "${OUT_FILE}"
find "${BACKUP_DIR}" -type f -name "${PG_DB}_*.dump.enc" -mtime "+${RETENTION_DAYS}" -delete
echo "Backup written: ${OUT_FILE}"
