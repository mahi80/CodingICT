#!/usr/bin/env bash
# Rehearse state backup and restore in a throwaway directory. It never touches the real artifacts directory.
# The PostgreSQL leg runs only when DRILL_DATABASE_URL (source) and DRILL_RESTORE_DATABASE_URL (throwaway target)
# are set; never point DRILL_RESTORE_DATABASE_URL at a database you care about, restore replaces the schema.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="$(mktemp -d)"
trap 'rm -rf "$WORK"' EXIT
SRC="$WORK/src"
mkdir -p "$SRC/flows" "$SRC/e2e" "$SRC/models/demo"
printf '{"id":"flow-demo"}\n' > "$SRC/flows/demo.json"
printf '{"run":"drill"}\n' > "$SRC/e2e/run-drill.json"
printf 'model-weights\n' > "$SRC/models/demo/model.bin"
printf 'sqlite-placeholder\n' > "$SRC/workflow.sqlite"

echo "1/5 backup without models"
ARTIFACTS="$SRC" DATABASE_URL="" "$HERE/state_backup.sh" "$WORK/backup" >/dev/null
listing="$(tar -tzf "$WORK/backup/artifacts.tgz")"
if printf '%s\n' "$listing" | grep -qE '^\./models(/|$)'; then
  echo "FAIL: models were included in the default backup"; exit 1
fi
if [ -e "$WORK/backup/database.dump" ]; then
  echo "FAIL: database dump written without DATABASE_URL"; exit 1
fi
( cd "$WORK/backup" && sha256sum -c SHA256SUMS >/dev/null ) || { echo "FAIL: checksum manifest"; exit 1; }

echo "2/5 tampered backup is rejected"
cp -R "$WORK/backup" "$WORK/tampered"
printf 'x' >> "$WORK/tampered/artifacts.tgz"
if ARTIFACTS="$WORK/should-not-exist" DATABASE_URL="" "$HERE/state_restore.sh" "$WORK/tampered" >/dev/null 2>&1; then
  echo "FAIL: restore accepted a tampered backup"; exit 1
fi
if [ -e "$WORK/should-not-exist" ]; then
  echo "FAIL: restore wrote artifacts before checking checksums"; exit 1
fi

echo "3/5 restore without models"
DST="$WORK/restore"
ARTIFACTS="$DST" DATABASE_URL="" "$HERE/state_restore.sh" "$WORK/backup" >/dev/null
cmp "$SRC/flows/demo.json" "$DST/flows/demo.json"
cmp "$SRC/e2e/run-drill.json" "$DST/e2e/run-drill.json"
cmp "$SRC/workflow.sqlite" "$DST/workflow.sqlite"
if [ -e "$DST/models" ]; then
  echo "FAIL: models should be absent in the default restore (they ship in the image)"; exit 1
fi

echo "4/5 backup and restore including models"
ARTIFACTS="$SRC" INCLUDE_MODELS=1 DATABASE_URL="" "$HERE/state_backup.sh" "$WORK/backup-models" >/dev/null
DST2="$WORK/restore-models"
ARTIFACTS="$DST2" DATABASE_URL="" "$HERE/state_restore.sh" "$WORK/backup-models" >/dev/null
cmp "$SRC/models/demo/model.bin" "$DST2/models/demo/model.bin"

echo "5/5 database dump and restore"
if [ -n "${DRILL_DATABASE_URL:-}" ]; then
  [ -n "${DRILL_RESTORE_DATABASE_URL:-}" ] || {
    echo "FAIL: set DRILL_RESTORE_DATABASE_URL to a throwaway target database"; exit 1; }
  ARTIFACTS="$SRC" DATABASE_URL="$DRILL_DATABASE_URL" "$HERE/state_backup.sh" "$WORK/backup-db" >/dev/null
  [ -f "$WORK/backup-db/database.dump" ] || { echo "FAIL: database.dump not written"; exit 1; }
  ( cd "$WORK/backup-db" && sha256sum -c SHA256SUMS >/dev/null )
  ARTIFACTS="$WORK/restore-db" DATABASE_URL="$DRILL_RESTORE_DATABASE_URL" CONFIRM=yes \
    "$HERE/state_restore.sh" "$WORK/backup-db" >/dev/null
  echo "   database dump created and restored into DRILL_RESTORE_DATABASE_URL"
else
  echo "   skipped: set DRILL_DATABASE_URL and DRILL_RESTORE_DATABASE_URL (throwaway target) to exercise pg_dump/pg_restore"
fi

echo "Backup/restore drill passed"
