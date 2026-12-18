#!/usr/bin/env bash
# Put a state_backup.sh result onto a new host. Stop the API first. Never restore over a live database by accident:
# the database step needs CONFIRM=yes. An encrypted backup (*.age) needs BACKUP_AGE_IDENTITY, the private key file.
# Checksums are verified before anything is decrypted or written.
#
#   ARTIFACTS=/app/artifacts DATABASE_URL=postgresql://... CONFIRM=yes BACKUP_AGE_IDENTITY=key.txt \
#     ./scripts/state_restore.sh backups/20261217-130000
#
# The database comes back the way it was saved. database.dump (pg_dump) goes through pg_restore. database.tgz (the
# export taken with the application's own login) goes through `python -m codingict.backup restore`, which needs Python
# with psycopg (PYTHON=..., default python3) and no PostgreSQL client tools: one transaction that replaces the schema,
# puts row-level security back on, and checks the tables and each tenant's rows before it commits.
#
# A backup with assurance.tgz (the assurance log and controls from PostgreSQL) also needs ASSURANCE_ADMIN_URL, the
# URL of the role that owns the assurance schema on the new host. Create the tables there first with
# `python -m codingict.assurance.pg`. The log is append-only: it is restored only into an empty log, never over one.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
IN="${1:?usage: state_restore.sh <backup dir>}"
ART="${ARTIFACTS:-${CODINGICT_ARTIFACTS:-artifacts}}"
PY="${PYTHON:-python3}"
TMP=""
DTMP=""
trap '[ -z "$TMP" ] || rm -f "${TMP:?}"; [ -z "$DTMP" ] || rm -rf "${DTMP:?}"' EXIT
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
  TMP="$(mktemp)"
  dec artifacts.tgz > "$TMP"
  mkdir -p "$ART"; tar -xzf "$TMP" -C "$ART"
else
  mkdir -p "$ART"; tar -xzf "$IN/artifacts.tgz" -C "$ART"
fi
echo "Artifacts restored into $ART"
if [ -f "$IN/database.dump" ] || [ -f "$IN/database.dump.age" ]; then
  if [ -z "${DATABASE_URL:-}" ]; then
    echo "a database dump was found but DATABASE_URL is not set; skipped." >&2
  else
    [ "${CONFIRM:-}" = "yes" ] || { echo "Set CONFIRM=yes to restore the database (it replaces the codingict schema)." >&2; exit 1; }
    dec database.dump | pg_restore --no-owner --no-privileges --clean --if-exists --dbname="$DATABASE_URL"
    echo "Database restored."
  fi
fi
if [ -f "$IN/database.tgz" ] || [ -f "$IN/database.tgz.age" ]; then
  if [ -z "${DATABASE_URL:-}" ]; then
    echo "a database export was found but DATABASE_URL is not set; skipped." >&2
  else
    [ "${CONFIRM:-}" = "yes" ] || { echo "Set CONFIRM=yes to restore the database (it replaces the codingict schema)." >&2; exit 1; }
    DTMP="$(mktemp -d)"
    dec database.tgz | tar -xzf - -C "$DTMP"
    # Every file is checked against the export's own manifest before the database is touched.
    PYTHONPATH="$HERE/../ml${PYTHONPATH:+:$PYTHONPATH}" "$PY" -m codingict.backup restore --in "$DTMP/database" --replace
    rm -rf "${DTMP:?}"; DTMP=""
    echo "Database restored."
  fi
fi
if [ -f "$IN/assurance.tgz" ] || [ -f "$IN/assurance.tgz.age" ]; then
  [ -n "${ASSURANCE_ADMIN_URL:-}" ] || { echo "an assurance backup was found; set ASSURANCE_ADMIN_URL (the owner of the assurance schema) to restore it." >&2; exit 1; }
  ASCHEMA="${CODINGICT_DB_SCHEMA:-codingict}_assurance"
  [[ "$ASCHEMA" =~ ^[a-z_][a-z0-9_]*$ ]] || { echo "CODINGICT_DB_SCHEMA must be a plain identifier" >&2; exit 1; }
  ROWS="$(psql "$ASSURANCE_ADMIN_URL" -Atc "SELECT (SELECT count(*) FROM \"$ASCHEMA\".log) + (SELECT count(*) FROM \"$ASCHEMA\".controls)" 2>/dev/null)" || {
    echo "the assurance tables are not set up in schema $ASCHEMA: run python -m codingict.assurance.pg first." >&2; exit 1; }
  [ "$ROWS" = "0" ] || { echo "the assurance log or controls in $ASCHEMA already hold $ROWS rows. The log is append-only and is never restored over; restore into a freshly set-up schema." >&2; exit 1; }
  ATMP="$(mktemp -d)"
  dec assurance.tgz | tar -xzf - -C "$ATMP"
  # One transaction: the log goes back in the order it was written, so its chain and its sequence are the same.
  psql "$ASSURANCE_ADMIN_URL" -q -v ON_ERROR_STOP=1 --single-transaction \
    -c "\copy \"$ASCHEMA\".log (tenant_id, at, kind, prev, hash, entry) FROM '$ATMP/log.csv' WITH (FORMAT csv)" \
    -c "\copy \"$ASCHEMA\".controls (tenant_id, body, updated) FROM '$ATMP/controls.csv' WITH (FORMAT csv)"
  rm -rf "$ATMP"
  echo "Assurance log and controls restored into $ASCHEMA. Open the QA audit page: it re-checks the chain and the roles."
fi
