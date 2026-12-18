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

echo "1/7 backup without models"
ARTIFACTS="$SRC" DATABASE_URL="" "$HERE/state_backup.sh" "$WORK/backup" >/dev/null
listing="$(tar -tzf "$WORK/backup/artifacts.tgz")"
if printf '%s\n' "$listing" | grep -qE '^\./models(/|$)'; then
  echo "FAIL: models were included in the default backup"; exit 1
fi
if [ -e "$WORK/backup/database.dump" ] || [ -e "$WORK/backup/database.tgz" ]; then
  echo "FAIL: database dump written without DATABASE_URL"; exit 1
fi
( cd "$WORK/backup" && sha256sum -c SHA256SUMS >/dev/null ) || { echo "FAIL: checksum manifest"; exit 1; }

echo "2/7 tampered backup is rejected"
cp -R "$WORK/backup" "$WORK/tampered"
printf 'x' >> "$WORK/tampered/artifacts.tgz"
if ARTIFACTS="$WORK/should-not-exist" DATABASE_URL="" "$HERE/state_restore.sh" "$WORK/tampered" >/dev/null 2>&1; then
  echo "FAIL: restore accepted a tampered backup"; exit 1
fi
if [ -e "$WORK/should-not-exist" ]; then
  echo "FAIL: restore wrote artifacts before checking checksums"; exit 1
fi

echo "3/7 restore without models"
DST="$WORK/restore"
ARTIFACTS="$DST" DATABASE_URL="" "$HERE/state_restore.sh" "$WORK/backup" >/dev/null
cmp "$SRC/flows/demo.json" "$DST/flows/demo.json"
cmp "$SRC/e2e/run-drill.json" "$DST/e2e/run-drill.json"
cmp "$SRC/workflow.sqlite" "$DST/workflow.sqlite"
if [ -e "$DST/models" ]; then
  echo "FAIL: models should be absent in the default restore (they ship in the image)"; exit 1
fi

echo "4/7 backup and restore including models"
ARTIFACTS="$SRC" INCLUDE_MODELS=1 DATABASE_URL="" "$HERE/state_backup.sh" "$WORK/backup-models" >/dev/null
DST2="$WORK/restore-models"
ARTIFACTS="$DST2" DATABASE_URL="" "$HERE/state_restore.sh" "$WORK/backup-models" >/dev/null
cmp "$SRC/models/demo/model.bin" "$DST2/models/demo/model.bin"

echo "5/7 encrypted backup leaves no plaintext and restores with the key"
if command -v age-keygen >/dev/null; then
  age-keygen -o "$WORK/key.txt" 2>/dev/null
  PUB="$(age-keygen -y "$WORK/key.txt")"
  ARTIFACTS="$SRC" DATABASE_URL="" BACKUP_AGE_RECIPIENT="$PUB" "$HERE/state_backup.sh" "$WORK/backup-enc" >/dev/null
  [ -f "$WORK/backup-enc/artifacts.tgz.age" ] && [ ! -e "$WORK/backup-enc/artifacts.tgz" ] || {
    echo "FAIL: encrypted backup left plaintext or wrote no ciphertext"; exit 1; }
  if grep -aq "flow-demo" "$WORK/backup-enc/artifacts.tgz.age"; then echo "FAIL: ciphertext contains plaintext"; exit 1; fi
  ARTIFACTS="$WORK/restore-enc" DATABASE_URL="" BACKUP_AGE_IDENTITY="$WORK/key.txt" "$HERE/state_restore.sh" "$WORK/backup-enc" >/dev/null
  cmp "$SRC/flows/demo.json" "$WORK/restore-enc/flows/demo.json"
  echo "6/7 wrong key or no key is refused and writes nothing"
  age-keygen -o "$WORK/other.txt" 2>/dev/null
  if ARTIFACTS="$WORK/no-write" DATABASE_URL="" BACKUP_AGE_IDENTITY="$WORK/other.txt" "$HERE/state_restore.sh" "$WORK/backup-enc" >/dev/null 2>&1; then
    echo "FAIL: restore succeeded with the wrong key"; exit 1; fi
  if ARTIFACTS="$WORK/no-write" DATABASE_URL="" "$HERE/state_restore.sh" "$WORK/backup-enc" >/dev/null 2>&1; then
    echo "FAIL: restore succeeded without a key"; exit 1; fi
  [ ! -e "$WORK/no-write/flows" ] || { echo "FAIL: a refused restore wrote artifacts"; exit 1; }
  if ARTIFACTS="$SRC" DATABASE_URL="" BACKUP_ENCRYPT=required "$HERE/state_backup.sh" "$WORK/backup-plain" >/dev/null 2>&1; then
    echo "FAIL: BACKUP_ENCRYPT=required wrote a plaintext backup"; exit 1; fi
else
  echo "   skipped: install age (age-keygen) to exercise encrypted backups"
fi

echo "7/7 database dump and restore"
if [ -n "${DRILL_DATABASE_URL:-}" ]; then
  [ -n "${DRILL_RESTORE_DATABASE_URL:-}" ] || {
    echo "FAIL: set DRILL_RESTORE_DATABASE_URL to a throwaway target database"; exit 1; }
  ARTIFACTS="$SRC" DATABASE_URL="$DRILL_DATABASE_URL" "$HERE/state_backup.sh" "$WORK/backup-db" >/dev/null
  # database.tgz with the application's own login (row-level security binds it); database.dump (pg_dump) with any other
  if [ -f "$WORK/backup-db/database.tgz" ]; then HOW="exported tenant by tenant (database.tgz)"
  elif [ -f "$WORK/backup-db/database.dump" ]; then HOW="dumped with pg_dump (database.dump)"
  else echo "FAIL: neither database.tgz nor database.dump was written"; exit 1; fi
  ( cd "$WORK/backup-db" && sha256sum -c SHA256SUMS >/dev/null )
  ARTIFACTS="$WORK/restore-db" DATABASE_URL="$DRILL_RESTORE_DATABASE_URL" CONFIRM=yes \
    "$HERE/state_restore.sh" "$WORK/backup-db" >/dev/null
  echo "   database $HOW and restored into DRILL_RESTORE_DATABASE_URL"
else
  echo "   skipped: set DRILL_DATABASE_URL and DRILL_RESTORE_DATABASE_URL (throwaway target) to exercise the database leg"
fi

echo "Backup/restore drill passed"
