#!/usr/bin/env bash
# Take the running state with you when moving between hosts (Render -> Azure/AWS/Kubernetes, or back).
# Code, trained models and the public-domain code sets are already in git; this covers what git must not hold:
#   artifacts/  flows people built, coder feedback, training jobs/datasets (and SQLite files when DATABASE_URL is unset)
#   database    encounters, audit log, sign-in approvals (only when DATABASE_URL points at PostgreSQL)
# The output contains emails and clinical text. Keep it private; it is gitignored under backups/.
#
#   ARTIFACTS=/app/artifacts DATABASE_URL=postgresql://... ./scripts/state_backup.sh [outdir]
set -euo pipefail
OUT="${1:-backups/$(date +%Y%m%d-%H%M%S)}"
ART="${ARTIFACTS:-${CODINGICT_ARTIFACTS:-artifacts}}"
SCHEMA="${CODINGICT_DB_SCHEMA:-codingict}"
mkdir -p "$OUT"
# models ship in the image, so they are left out unless you retrained them (set INCLUDE_MODELS=1)
EXCL=(--exclude=models)
[ "${INCLUDE_MODELS:-0}" = "1" ] && EXCL=()
tar -czf "$OUT/artifacts.tgz" "${EXCL[@]}" -C "$ART" .
if [ -n "${DATABASE_URL:-}" ]; then
  pg_dump --no-owner --no-privileges --schema="$SCHEMA" --format=custom --file="$OUT/database.dump" "$DATABASE_URL"
fi
( cd "$OUT" && sha256sum * > SHA256SUMS )
echo "State saved in $OUT:"; ls -la "$OUT"
