#!/usr/bin/env bash
# Put a state_backup.sh result onto a new host. Stop the API first. Never restore over a live database by accident:
# the database step needs CONFIRM=yes. An encrypted backup (*.age) needs BACKUP_AGE_IDENTITY, the private key file.
# Checksums are verified before anything is decrypted or written.
#
#   ARTIFACTS=/app/artifacts DATABASE_URL=postgresql://... CONFIRM=yes BACKUP_AGE_IDENTITY=key.txt \
#     ./scripts/state_restore.sh backups/20261217-130000
set -euo pipefail
IN="${1:?usage: state_restore.sh <backup dir>}"
ART="${ARTIFACTS:-${CODINGICT_ARTIFACTS:-artifacts}}"
( cd "$IN" && sha256sum -c SHA256SUMS )
dec() {  # print a backup file's plaintext on stdout
  if [ -f "$IN/$1.age" ]; then
    [ -n "${BACKUP_AGE_IDENTITY:-}" ] || { echo "$1 is encrypted; set BACKUP_AGE_IDENTITY to the private key file." >&2; return 1; }
    age -d -i "$BACKUP_AGE_IDENTITY" "$IN/$1.age"
  else
    cat "$IN/$1"
  fi
}
if [ -f "$IN/artifacts.tgz.age" ]; then
  # decrypt fully before writing anything, so a wrong key leaves the target untouched
  TMP="$(mktemp)"; trap 'rm -f "$TMP"' EXIT
  dec artifacts.tgz > "$TMP"
  mkdir -p "$ART"; tar -xzf "$TMP" -C "$ART"
else
  mkdir -p "$ART"; tar -xzf "$IN/artifacts.tgz" -C "$ART"
fi
echo "Artifacts restored into $ART"
if [ -f "$IN/database.dump" ] || [ -f "$IN/database.dump.age" ]; then
  [ -n "${DATABASE_URL:-}" ] || { echo "a database dump was found but DATABASE_URL is not set; skipped." >&2; exit 0; }
  [ "${CONFIRM:-}" = "yes" ] || { echo "Set CONFIRM=yes to restore the database (it replaces the codingict schema)." >&2; exit 1; }
  dec database.dump | pg_restore --no-owner --no-privileges --clean --if-exists --dbname="$DATABASE_URL"
  echo "Database restored."
fi
