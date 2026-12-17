#!/usr/bin/env bash
# Put a state_backup.sh result onto a new host. Stop the API first. Never restore over a live database by accident:
# the database step needs CONFIRM=yes.
#
#   ARTIFACTS=/app/artifacts DATABASE_URL=postgresql://... CONFIRM=yes ./scripts/state_restore.sh backups/20261217-130000
set -euo pipefail
IN="${1:?usage: state_restore.sh <backup dir>}"
ART="${ARTIFACTS:-${CODINGICT_ARTIFACTS:-artifacts}}"
( cd "$IN" && sha256sum -c SHA256SUMS )
mkdir -p "$ART"
tar -xzf "$IN/artifacts.tgz" -C "$ART"
echo "Artifacts restored into $ART"
if [ -f "$IN/database.dump" ]; then
  [ -n "${DATABASE_URL:-}" ] || { echo "database.dump found but DATABASE_URL is not set; skipped." >&2; exit 0; }
  [ "${CONFIRM:-}" = "yes" ] || { echo "Set CONFIRM=yes to restore the database (it replaces the codingict schema)." >&2; exit 1; }
  pg_restore --no-owner --no-privileges --clean --if-exists --dbname="$DATABASE_URL" "$IN/database.dump"
  echo "Database restored."
fi
