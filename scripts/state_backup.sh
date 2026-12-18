#!/usr/bin/env bash
# Take the running state with you when moving between hosts (Render -> Azure/AWS/Kubernetes, or back).
# Code, trained models and the public-domain code sets are already in git; this covers what git must not hold:
#   artifacts/  flows people built, coder feedback, training jobs/datasets (and SQLite files when DATABASE_URL is unset)
#   database    encounters, claims, audit log, sign-in approvals (only when DATABASE_URL points at PostgreSQL)
# The output contains emails and clinical text. Keep it private; it is gitignored under backups/, and every file is
# written for its owner only.
#
# Encryption (age, https://age-encryption.org): set BACKUP_AGE_RECIPIENT to an age public key (or a file of them)
# and each file is encrypted to it; no plaintext is left in the backup folder. The private key stays off this host.
# BACKUP_ENCRYPT=required refuses to write an unencrypted backup (use it wherever real patient data lives).
# The database export for the application's own login (below) and the assurance rows pass through a private temporary
# folder that is removed again; point TMPDIR at encrypted or memory-backed storage where that matters.
#
#   ARTIFACTS=/app/artifacts DATABASE_URL=postgresql://... BACKUP_AGE_RECIPIENT=age1... ./scripts/state_backup.sh [outdir]
#
# The database, one of two ways, chosen by asking the database which applies to the login in DATABASE_URL:
#   database.tgz   The application's own login. Row-level security hides every tenant's rows from it and pg_dump
#                  refuses to run, so the rows are read tenant by tenant in one snapshot by `python -m codingict.backup`,
#                  which also checks against the database's own count that no tenant was left out. It needs Python with
#                  psycopg (PYTHON=..., default python3) and no PostgreSQL client tools. BACKUP_TENANTS="a b" names
#                  tenants it could not find by itself; BACKUP_ALLOW_UNVERIFIED=1 keeps a backup whose tables could not
#                  be counted (too large, or changing), and its manifest says which.
#   database.dump  A login that row-level security does not bind (a superuser or a role with BYPASSRLS): pg_dump, custom
#                  format. Use this on a large or busy database.
#
# The assurance log and controls, when they live in PostgreSQL (the API has ASSURANCE_DATABASE_URL), sit in their own
# schema owned by a separate role. Set ASSURANCE_ADMIN_URL to that owner's URL and their rows are saved too, as
# assurance.tgz (two CSV files, written with psql so it does not matter if your client tools are newer or older than
# the server). Only the rows: the tables, grants and triggers are made again on the new host by
# `python -m codingict.assurance.pg`, with that host's own role names.
set -euo pipefail
umask 077
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
OUT="${1:-backups/$(date +%Y%m%d-%H%M%S)}"
ART="${ARTIFACTS:-${CODINGICT_ARTIFACTS:-artifacts}}"
SCHEMA="${CODINGICT_DB_SCHEMA:-codingict}"
REC="${BACKUP_AGE_RECIPIENT:-}"
PY="${PYTHON:-python3}"
db_tool() {  # this repository's own copy of the package, wherever the script is run from
  PYTHONPATH="$HERE/../ml${PYTHONPATH:+:$PYTHONPATH}" CODINGICT_DB_SCHEMA="$SCHEMA" CODINGICT_ARTIFACTS="$ART" "$PY" -m codingict.backup "$@"
}
if [ "${BACKUP_ENCRYPT:-}" = "required" ] && [ -z "$REC" ]; then
  echo "BACKUP_ENCRYPT=required but BACKUP_AGE_RECIPIENT is not set; refusing to write an unencrypted backup." >&2
  exit 1
fi
if [ -n "$REC" ]; then
  command -v age >/dev/null || { echo "age is not installed" >&2; exit 1; }
  if [ -f "$REC" ]; then RARGS=(-R "$REC"); else RARGS=(-r "$REC"); fi
fi
mkdir -p "$OUT"
# Every file is written as <name>.partial and only takes its real name once the whole backup has succeeded. A run that
# fails part-way (a dump the database refuses, a tenant left out, a full disk) leaves no file that looks like a backup.
PARTS=()
ATMP=""
DTMP=""
trap 'st=$?; rm -f "${OUT:?}"/*.partial; [ -z "$ATMP" ] || rm -rf "${ATMP:?}"; [ -z "$DTMP" ] || rm -rf "${DTMP:?}"; [ "$st" -eq 0 ] || echo "Backup FAILED: nothing was saved in $OUT (see the error above)." >&2' EXIT
# models ship in the image, so they are left out unless you retrained them (set INCLUDE_MODELS=1)
EXCL=(--exclude=models)
[ "${INCLUDE_MODELS:-0}" = "1" ] && EXCL=()
if [ -n "$REC" ]; then
  tar -czf - "${EXCL[@]}" -C "$ART" . | age "${RARGS[@]}" -o "$OUT/artifacts.tgz.age.partial"; PARTS+=(artifacts.tgz.age)
else
  tar -czf "$OUT/artifacts.tgz.partial" "${EXCL[@]}" -C "$ART" .; PARTS+=(artifacts.tgz)
fi
if [ -n "${DATABASE_URL:-}" ]; then
  BOUND=0; db_tool bound >/dev/null 2>&1 || BOUND=$?
  if [ "$BOUND" -eq 0 ]; then
    DTMP="$(mktemp -d)"
    DARGS=()
    for t in ${BACKUP_TENANTS:-}; do DARGS+=(--tenant "$t"); done
    [ "${BACKUP_ALLOW_UNVERIFIED:-0}" = "1" ] && DARGS+=(--allow-unverified)
    db_tool dump --out "$DTMP/database" ${DARGS[@]+"${DARGS[@]}"}
    if [ -n "$REC" ]; then
      tar -czf - -C "$DTMP" database | age "${RARGS[@]}" -o "$OUT/database.tgz.age.partial"; PARTS+=(database.tgz.age)
    else
      tar -czf "$OUT/database.tgz.partial" -C "$DTMP" database; PARTS+=(database.tgz)
    fi
    rm -rf "${DTMP:?}"; DTMP=""
  else
    # 3 is the tool's answer "row-level security does not bind this login". Anything else means it could not ask
    # (no Python with psycopg here, say): pg_dump then either dumps everything or refuses, and never half of it.
    [ "$BOUND" -eq 3 ] || echo "note: could not ask the database whether row-level security binds this login ($PY -m codingict.backup bound exited $BOUND); using pg_dump." >&2
    if [ -n "$REC" ]; then
      pg_dump --no-owner --no-privileges --schema="$SCHEMA" --format=custom "$DATABASE_URL" | age "${RARGS[@]}" -o "$OUT/database.dump.age.partial"; PARTS+=(database.dump.age)
    else
      pg_dump --no-owner --no-privileges --schema="$SCHEMA" --format=custom --file="$OUT/database.dump.partial" "$DATABASE_URL"; PARTS+=(database.dump)
    fi
  fi
fi
if [ -n "${ASSURANCE_ADMIN_URL:-}" ]; then
  ASCHEMA="${SCHEMA}_assurance"
  [[ "$ASCHEMA" =~ ^[a-z_][a-z0-9_]*$ ]] || { echo "CODINGICT_DB_SCHEMA must be a plain identifier" >&2; exit 1; }
  ATMP="$(mktemp -d)"
  # Both tables in one snapshot, the log in the order it was written.
  psql "$ASSURANCE_ADMIN_URL" -q -v ON_ERROR_STOP=1 \
    -c "BEGIN ISOLATION LEVEL REPEATABLE READ" \
    -c "\copy (SELECT tenant_id, at, kind, prev, hash, entry FROM \"$ASCHEMA\".log ORDER BY seq) TO '$ATMP/log.csv' WITH (FORMAT csv)" \
    -c "\copy (SELECT tenant_id, body, updated FROM \"$ASCHEMA\".controls ORDER BY tenant_id) TO '$ATMP/controls.csv' WITH (FORMAT csv)" \
    -c "COMMIT"
  if [ -n "$REC" ]; then
    tar -czf - -C "$ATMP" log.csv controls.csv | age "${RARGS[@]}" -o "$OUT/assurance.tgz.age.partial"; PARTS+=(assurance.tgz.age)
  else
    tar -czf "$OUT/assurance.tgz.partial" -C "$ATMP" log.csv controls.csv; PARTS+=(assurance.tgz)
  fi
  rm -rf "$ATMP"; ATMP=""
fi
rm -f "$OUT/SHA256SUMS"
for f in "${PARTS[@]}"; do mv "$OUT/$f.partial" "$OUT/$f"; done
( cd "$OUT" && sha256sum "${PARTS[@]}" > SHA256SUMS )
echo "State saved in $OUT$([ -n "$REC" ] && echo ' (encrypted with age)'):"; ls -la "$OUT"
