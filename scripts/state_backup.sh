#!/usr/bin/env bash
# Take the running state with you when moving between hosts (Render -> Azure/AWS/Kubernetes, or back).
# Code, trained models and the public-domain code sets are already in git; this covers what git must not hold:
#   artifacts/  flows people built, coder feedback, training jobs/datasets (and SQLite files when DATABASE_URL is unset)
#   database    encounters, audit log, sign-in approvals (only when DATABASE_URL points at PostgreSQL)
# The output contains emails and clinical text. Keep it private; it is gitignored under backups/.
#
# Encryption (age, https://age-encryption.org): set BACKUP_AGE_RECIPIENT to an age public key (or a file of them)
# and each file is encrypted to it; the plaintext is never left on disk. The private key stays off this host.
# BACKUP_ENCRYPT=required refuses to write an unencrypted backup (use it wherever real patient data lives).
#
#   ARTIFACTS=/app/artifacts DATABASE_URL=postgresql://... BACKUP_AGE_RECIPIENT=age1... ./scripts/state_backup.sh [outdir]
set -euo pipefail
OUT="${1:-backups/$(date +%Y%m%d-%H%M%S)}"
ART="${ARTIFACTS:-${CODINGICT_ARTIFACTS:-artifacts}}"
SCHEMA="${CODINGICT_DB_SCHEMA:-codingict}"
REC="${BACKUP_AGE_RECIPIENT:-}"
if [ "${BACKUP_ENCRYPT:-}" = "required" ] && [ -z "$REC" ]; then
  echo "BACKUP_ENCRYPT=required but BACKUP_AGE_RECIPIENT is not set; refusing to write an unencrypted backup." >&2
  exit 1
fi
if [ -n "$REC" ]; then
  command -v age >/dev/null || { echo "age is not installed" >&2; exit 1; }
  if [ -f "$REC" ]; then RARGS=(-R "$REC"); else RARGS=(-r "$REC"); fi
fi
mkdir -p "$OUT"
# models ship in the image, so they are left out unless you retrained them (set INCLUDE_MODELS=1)
EXCL=(--exclude=models)
[ "${INCLUDE_MODELS:-0}" = "1" ] && EXCL=()
if [ -n "$REC" ]; then
  tar -czf - "${EXCL[@]}" -C "$ART" . | age "${RARGS[@]}" -o "$OUT/artifacts.tgz.age"
else
  tar -czf "$OUT/artifacts.tgz" "${EXCL[@]}" -C "$ART" .
fi
if [ -n "${DATABASE_URL:-}" ]; then
  if [ -n "$REC" ]; then
    pg_dump --no-owner --no-privileges --schema="$SCHEMA" --format=custom "$DATABASE_URL" | age "${RARGS[@]}" -o "$OUT/database.dump.age"
  else
    pg_dump --no-owner --no-privileges --schema="$SCHEMA" --format=custom --file="$OUT/database.dump" "$DATABASE_URL"
  fi
fi
( cd "$OUT" && sha256sum * > SHA256SUMS )
echo "State saved in $OUT$([ -n "$REC" ] && echo ' (encrypted with age)'):"; ls -la "$OUT"
