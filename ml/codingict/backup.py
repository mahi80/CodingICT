"""A database backup that the application's own login can take, and its restore.

pg_dump cannot do it. Every tenant table has forced row-level security, so a login that is not a superuser sees no
rows until it says which tenant it is reading, and pg_dump refuses to dump such a table. This module reads the tables
tenant by tenant inside one snapshot, and needs nothing but this package: no pg_dump, no psql.

    python -m codingict.backup dump --out <folder> [--tenant <id> ...] [--allow-unverified]
    python -m codingict.backup check --in <folder>
    python -m codingict.backup restore --in <folder> [--replace] [--schema <name>]
    python -m codingict.backup bound        # exit 0: row-level security binds this login; 3: it does not; 2: error

DATABASE_URL, CODINGICT_DB_SCHEMA and CODINGICT_ARTIFACTS are read as the application reads them.

What a backup folder holds:
    manifest.json        the schema as the database describes it, rows per table and per tenant, a SHA-256 per file,
                         how each table was checked, sequence values, and what was not carried (grants)
    data/<table>.copy    the rows, in PostgreSQL's COPY text format
    restore.sql          the same restore as a psql script, for a day this module cannot be used; it checks nothing
The files hold every tenant's rows in the clear. They are written for their owner only; encrypt them before they
leave the host (scripts/state_backup.sh does, with BACKUP_AGE_RECIPIENT).

How it knows no tenant was left out. The tenants it reads are those it can find: the shared workspace, the tenant
folders under the artifacts directory, the register of tenants and tenant ids kept in tables without row-level
security, the email domains of the people who sign in, and any named with --tenant. A tenant none of those name
would be missed without a trace. So for every tenant table the rows written are compared with the database's own
count of the table, which row-level security does not bind. ANALYZE gives that count exactly when it reads the whole
table, which it does up to 300 x default_statistics_target pages (30,000 pages, about 230 MB, by default). A larger
table is counted by VACUUM with page skipping disabled, which visits every page; on a large table that takes time,
twice. The backup fails when count and rows differ, when the table changed while it was being read, or when the
table could not be counted (more than 16 million rows, or owned by another role); --allow-unverified keeps such a
backup, and the manifest then says which tables were not checked. The count is taken just before and just after the
rows are read, so run the backup at a quiet moment: rows added and removed again in between could hide a missing
tenant that holds exactly as many. On a busy or very large database, use pg_dump with a role that row-level security
does not bind.

Restore runs in one transaction: tables, rows, sequences, then indexes, constraints and row-level security. Before
it commits it checks that every table took the rows the manifest counts, that the schema it made is the one the
manifest describes, and that each tenant finds its own rows under the policies. A data file that was changed, or a
manifest that no longer matches its own fingerprint, is refused before the database is touched, and each statement
is sent so that the server accepts exactly one. That catches damage and accidents; it does not make an untrusted
backup safe. Like any database dump, a backup is run when it is restored, and it decides every row of the database
it restores: restore only one you made and kept safe.

It writes out again what this application's schema holds: tables, their columns and defaults, sequences, primary
key, unique, check and foreign key constraints, indexes, row-level security and its policies, and comments on tables,
columns and policies. Ownership and grants are not carried (the login that restores owns what it restores); the
manifest lists the grants it found. Anything else in the schema (a view, a function, a trigger, a partitioned table)
stops the backup, saying what it found.

Tested on PostgreSQL 16 and 18. The two describe a schema in the same words here (18's separate entry for each
NOT NULL is left to the columns), so a backup taken on one restores on the other.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
import time
from pathlib import Path

FORMAT = 1
DEFAULT_TENANT = "default"
UNASSIGNED = "unassigned"        # db.UNASSIGNED: saved flow rows whose encounter is gone are kept under this tenant
NOT_BOUND = 3                    # exit status of `bound` when row-level security does not bind the login
_IDENT = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
_TENANT = re.compile(r"^[a-z0-9][a-z0-9-]{0,59}$")
_TABLE = re.compile(r"^[A-Za-z0-9_]{1,63}$")                      # a table's name is also its file's name
_INDEX = re.compile(r"^CREATE (UNIQUE )?INDEX ")
COMMANDS = {"r": "SELECT", "a": "INSERT", "w": "UPDATE", "d": "DELETE", "*": "ALL"}
KINDS = {"columns": "column", "constraints": "constraint", "indexes": "index", "policies": "policy"}
EXACT_ROWS = 16_000_000          # pg_class.reltuples is a 4-byte float: whole numbers are exact only below 2^24
LOCK_WAIT = "60s"                # how long a restore waits for the tables it replaces before giving up
# Whatever this login's own settings are, rows are written so that they read back the same anywhere (as pg_dump does):
# dates as year-month-day, floating-point numbers with every digit, and no time limit that could cut a table short.
SESSION = ("DateStyle = ISO", "IntervalStyle = postgres", "extra_float_digits = 3",
           "statement_timeout = 0", "idle_in_transaction_session_timeout = 0")


class BackupError(RuntimeError):
    pass


def q(name: str) -> str:
    """An identifier, quoted for SQL."""
    return '"' + name.replace('"', '""') + '"'


def _lit(text: str) -> str:
    return "'" + text.replace("'", "''") + "'"


def _schema(name: str | None = None) -> str:
    s = (name or os.environ.get("CODINGICT_DB_SCHEMA") or "codingict").strip().lower()
    if not _IDENT.match(s):
        raise BackupError(f"the schema must be a plain identifier, got {s!r}")
    return s


def _connect(url: str | None):
    url = url or (os.environ.get("DATABASE_URL") or "").strip()
    if not url:
        raise BackupError("DATABASE_URL is not set: there is no PostgreSQL database to back up or restore")
    try:
        import psycopg
    except ImportError:
        raise BackupError("the psycopg package is not installed for this Python") from None
    conn = psycopg.connect(url, autocommit=True, client_encoding="UTF8")
    for setting in SESSION:
        conn.execute(f"SET {setting}")
    return conn


def _database_errors() -> tuple[type[BaseException], ...]:
    try:
        import psycopg
        return (psycopg.Error,)
    except ImportError:
        return ()


def _ns(conn, schema: str) -> int | None:
    row = conn.execute("SELECT oid FROM pg_namespace WHERE nspname = %s", (schema,)).fetchone()
    return row[0] if row else None


# ----------------------------------------------------------------------------------------------- reading the schema
def unsupported(conn, schema: str) -> list[str]:
    """What the schema holds that this module cannot write out again. Empty for the application's own schema."""
    ns = {"ns": _ns(conn, schema)}
    found: list[str] = []

    def add(label: str, sql: str) -> None:
        names = [r[0] for r in conn.execute(sql, ns).fetchall()]
        if names:
            found.append(f"{label}: {', '.join(sorted(names)[:8])}" + (" ..." if len(names) > 8 else ""))
    add("views", "SELECT relname FROM pg_class WHERE relnamespace = %(ns)s AND relkind IN ('v', 'm')")
    add("partitioned or foreign tables", "SELECT relname FROM pg_class WHERE relnamespace = %(ns)s AND relkind IN ('p', 'f', 'I')")
    add("tables that are partitions or inherit", "SELECT c.relname FROM pg_class c WHERE c.relnamespace = %(ns)s AND c.relkind = 'r' "
        "AND (c.relispartition OR EXISTS (SELECT 1 FROM pg_inherits i WHERE i.inhrelid = c.oid OR i.inhparent = c.oid))")
    add("unlogged or temporary tables", "SELECT relname FROM pg_class WHERE relnamespace = %(ns)s AND relkind = 'r' AND relpersistence <> 'p'")
    add("tables with storage options", "SELECT relname FROM pg_class WHERE relnamespace = %(ns)s AND relkind = 'r' AND reloptions IS NOT NULL")
    add("tables whose names cannot be file names", "SELECT relname FROM pg_class WHERE relnamespace = %(ns)s AND relkind = 'r' "
        "AND relname !~ '^[A-Za-z0-9_]{1,63}$'")
    add("functions", "SELECT proname FROM pg_proc WHERE pronamespace = %(ns)s")
    add("triggers", "SELECT t.tgname FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid WHERE c.relnamespace = %(ns)s AND NOT t.tgisinternal")
    add("rules", "SELECT r.rulename FROM pg_rewrite r JOIN pg_class c ON c.oid = r.ev_class WHERE c.relnamespace = %(ns)s AND c.relkind = 'r'")
    # every type but the row type each table and sequence has, and the array type of that
    add("types", "SELECT t.typname FROM pg_type t LEFT JOIN pg_class c ON c.oid = t.typrelid "
        "LEFT JOIN pg_type e ON e.oid = t.typelem AND t.typcategory = 'A' LEFT JOIN pg_class ec ON ec.oid = e.typrelid "
        "WHERE t.typnamespace = %(ns)s AND NOT (t.typtype = 'c' AND coalesce(c.relkind IN ('r', 'S', 'v', 'm', 'p', 'f'), false)) "
        "AND NOT (t.typcategory = 'A' AND coalesce(e.typtype = 'c' AND ec.relkind IN ('r', 'S', 'v', 'm', 'p', 'f'), false))")
    add("identity or generated columns", "SELECT c.relname || '.' || a.attname FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid "
        "WHERE c.relnamespace = %(ns)s AND c.relkind = 'r' AND a.attnum > 0 AND NOT a.attisdropped AND (a.attidentity <> '' OR a.attgenerated <> '')")
    add("extended statistics", "SELECT stxname FROM pg_statistic_ext WHERE stxnamespace = %(ns)s")
    add("NOT NULL constraints that were never checked against the rows",
        "SELECT conname FROM pg_constraint WHERE connamespace = %(ns)s AND contype::text = 'n' AND NOT convalidated")
    add("operators, collations or text search objects",
        "SELECT oprname FROM pg_operator WHERE oprnamespace = %(ns)s UNION ALL SELECT collname FROM pg_collation WHERE collnamespace = %(ns)s "
        "UNION ALL SELECT conname FROM pg_conversion WHERE connamespace = %(ns)s UNION ALL SELECT opcname FROM pg_opclass WHERE opcnamespace = %(ns)s "
        "UNION ALL SELECT opfname FROM pg_opfamily WHERE opfnamespace = %(ns)s UNION ALL SELECT cfgname FROM pg_ts_config WHERE cfgnamespace = %(ns)s "
        "UNION ALL SELECT dictname FROM pg_ts_dict WHERE dictnamespace = %(ns)s UNION ALL SELECT prsname FROM pg_ts_parser WHERE prsnamespace = %(ns)s "
        "UNION ALL SELECT tmplname FROM pg_ts_template WHERE tmplnamespace = %(ns)s")
    add("comments on indexes, sequences or constraints",
        "SELECT c.relname FROM pg_class c WHERE c.relnamespace = %(ns)s AND c.relkind IN ('i', 'S') AND obj_description(c.oid, 'pg_class') IS NOT NULL "
        "UNION ALL SELECT k.conname FROM pg_constraint k WHERE k.connamespace = %(ns)s AND obj_description(k.oid, 'pg_constraint') IS NOT NULL")
    return found


def catalog(conn, schema: str) -> dict:
    """The schema's tables, sequences, constraints, indexes and row-level security, as the database describes them.
    Names inside expressions are written without the schema (it is the only one on the search path), so the same
    description comes out wherever the schema is restored. Run it with the search path set to the schema."""
    ns = _ns(conn, schema)
    tables = {}
    for oid, name, rls, forced, active, comment in conn.execute(
            "SELECT c.oid, c.relname, c.relrowsecurity, c.relforcerowsecurity, row_security_active(c.oid), obj_description(c.oid, 'pg_class') "
            "FROM pg_class c WHERE c.relnamespace = %s AND c.relkind = 'r' ORDER BY c.relname", (ns,)).fetchall():
        columns = [{"name": r[0], "type": r[1], "not_null": r[2], "default": r[3], "collation": r[4], "comment": r[5]}
                   for r in conn.execute(
                       "SELECT a.attname, format_type(a.atttypid, a.atttypmod), a.attnotnull, pg_get_expr(d.adbin, d.adrelid), "
                       "CASE WHEN a.attcollation <> t.typcollation THEN (SELECT collname FROM pg_collation WHERE oid = a.attcollation) END, "
                       "col_description(a.attrelid, a.attnum) "
                       "FROM pg_attribute a JOIN pg_type t ON t.oid = a.atttypid "
                       "LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum "
                       "WHERE a.attrelid = %s AND a.attnum > 0 AND NOT a.attisdropped ORDER BY a.attnum", (oid,)).fetchall()]
        # NOT NULL is read from the columns above. PostgreSQL 18 also lists each one as a constraint of its own
        # (kind n); those are left out, so that 16, 17 and 18 describe the same schema in the same words.
        constraints = [{"name": r[0], "kind": r[1], "definition": r[2]} for r in conn.execute(
            "SELECT conname, contype::text, pg_get_constraintdef(oid, true) FROM pg_constraint WHERE conrelid = %s AND contype::text <> 'n' "
            "ORDER BY array_position(ARRAY['p','u','x','c','f'], contype::text), conname", (oid,)).fetchall()]
        indexes = [{"name": r[0], "definition": r[1]} for r in conn.execute(
            "SELECT ci.relname, pg_get_indexdef(i.indexrelid, 0, true) FROM pg_index i JOIN pg_class ci ON ci.oid = i.indexrelid "
            "WHERE i.indrelid = %s AND NOT EXISTS (SELECT 1 FROM pg_constraint k WHERE k.conindid = i.indexrelid) ORDER BY ci.relname",
            (oid,)).fetchall()]
        policies = [{"name": r[0], "command": r[1], "permissive": r[2], "roles": r[3], "using": r[4], "check": r[5], "comment": r[6]}
                    for r in conn.execute(
                        "SELECT p.polname, p.polcmd::text, p.polpermissive, "
                        "ARRAY(SELECT CASE WHEN r = 0 THEN 'PUBLIC' ELSE quote_ident(pg_get_userbyid(r)) END FROM unnest(p.polroles) r ORDER BY 1), "
                        "pg_get_expr(p.polqual, p.polrelid), pg_get_expr(p.polwithcheck, p.polrelid), obj_description(p.oid, 'pg_policy') "
                        "FROM pg_policy p WHERE p.polrelid = %s ORDER BY p.polname", (oid,)).fetchall()]
        tables[name] = {"columns": columns, "constraints": constraints, "indexes": indexes, "row_security": rls, "forced": forced,
                        "policies": policies, "comment": comment, "bound": active}
    sequences = {}
    for row in conn.execute(
            "SELECT c.relname, format_type(s.seqtypid, NULL), s.seqstart, s.seqincrement, s.seqmin, s.seqmax, s.seqcache, s.seqcycle, "
            "(SELECT quote_ident(tc.relname) || '.' || quote_ident(a.attname) FROM pg_depend d JOIN pg_class tc ON tc.oid = d.refobjid "
            " JOIN pg_attribute a ON a.attrelid = d.refobjid AND a.attnum = d.refobjsubid "
            " WHERE d.classid = 'pg_class'::regclass AND d.objid = c.oid AND d.deptype IN ('a', 'i') LIMIT 1) "
            "FROM pg_sequence s JOIN pg_class c ON c.oid = s.seqrelid WHERE c.relnamespace = %s ORDER BY c.relname", (ns,)).fetchall():
        sequences[row[0]] = {"type": row[1], "start": row[2], "increment": row[3], "min": row[4], "max": row[5], "cache": row[6],
                             "cycle": row[7], "owned_by": row[8]}
    return {"tables": tables, "sequences": sequences}


def shape(cat: dict) -> dict:
    """The catalog without `bound`, which describes the login that looked and not the schema."""
    return {"sequences": cat["sequences"],
            "tables": {t: {k: v for k, v in d.items() if k != "bound"} for t, d in cat["tables"].items()}}


def fingerprint(cat: dict) -> str:
    """One hash for the shape of the schema."""
    return hashlib.sha256(json.dumps(shape(cat), sort_keys=True).encode()).hexdigest()


def _flat(cat: dict) -> dict[str, object]:
    out: dict[str, object] = {}
    for s, d in cat["sequences"].items():
        out[f"sequence {s}"] = "there"
        out.update({f"sequence {s}: {k}": v for k, v in d.items()})
    for t, d in cat["tables"].items():
        out[f"table {t}"] = "there"
        out[f"table {t}: order of columns"] = [c["name"] for c in d["columns"]]
        out.update({f"table {t}: {k}": d[k] for k in ("row_security", "forced", "comment")})
        for kind, word in KINDS.items():
            for item in d[kind]:
                out[f"table {t}: {word} {item['name']}"] = "there"
                out.update({f"table {t}: {word} {item['name']}: {k}": v for k, v in item.items() if k != "name"})
    return out


def differences(want: dict, made: dict) -> list[str]:
    """Where two descriptions of a schema differ, one line each."""
    a, b = _flat(want), _flat(made)
    return [f"{k}: the backup has {a.get(k, 'nothing')!r}, the database made {b.get(k, 'nothing')!r}"
            for k in sorted(a.keys() | b.keys()) if json.dumps(a.get(k, "nothing")) != json.dumps(b.get(k, "nothing"))]


def statements(cat: dict) -> tuple[list[str], list[str]]:
    """(before the rows, after the rows). Row-level security goes on after the rows, as pg_dump has it, so the login
    that owns the tables can put every tenant's rows back."""
    pre, post = [], []
    for name, s in cat["sequences"].items():
        pre.append(f"CREATE SEQUENCE {q(name)} AS {s['type']} START WITH {int(s['start'])} INCREMENT BY {int(s['increment'])} "
                   f"MINVALUE {int(s['min'])} MAXVALUE {int(s['max'])} CACHE {int(s['cache'])}{' CYCLE' if s['cycle'] else ''}")
    for name, t in cat["tables"].items():
        cols = []
        for c in t["columns"]:
            cols.append(f"{q(c['name'])} {c['type']}" + (f" COLLATE {q(c['collation'])}" if c["collation"] else "")
                        + (f" DEFAULT {c['default']}" if c["default"] is not None else "") + (" NOT NULL" if c["not_null"] else ""))
        pre.append(f"CREATE TABLE {q(name)} ({', '.join(cols)})")
    for name, s in cat["sequences"].items():
        if s["owned_by"]:
            pre.append(f"ALTER SEQUENCE {q(name)} OWNED BY {s['owned_by']}")
    for kinds in (("p", "u", "x", "c"), ("f",)):                 # foreign keys last: what they point at has its key by then
        for name, t in cat["tables"].items():
            for k in t["constraints"]:
                if k["kind"] in kinds:
                    post.append(f"ALTER TABLE {q(name)} ADD CONSTRAINT {q(k['name'])} {k['definition']}")
    for name, t in cat["tables"].items():
        for i in t["indexes"]:
            if not _INDEX.match(i["definition"]):                # the one place a whole statement comes from the catalog
                raise BackupError(f"index {i['name']} of table {name} is not described as CREATE INDEX")
            post.append(i["definition"])
        if t["comment"] is not None:
            post.append(f"COMMENT ON TABLE {q(name)} IS {_lit(t['comment'])}")
        post += [f"COMMENT ON COLUMN {q(name)}.{q(c['name'])} IS {_lit(c['comment'])}" for c in t["columns"] if c["comment"] is not None]
        for p in t["policies"]:
            post.append(f"CREATE POLICY {q(p['name'])} ON {q(name)} AS {'PERMISSIVE' if p['permissive'] else 'RESTRICTIVE'} "
                        f"FOR {COMMANDS[p['command']]} TO {', '.join(p['roles'])}"
                        + (f" USING ({p['using']})" if p["using"] is not None else "")
                        + (f" WITH CHECK ({p['check']})" if p["check"] is not None else ""))
            if p["comment"] is not None:
                post.append(f"COMMENT ON POLICY {q(p['name'])} ON {q(name)} IS {_lit(p['comment'])}")
        if t["row_security"]:
            post.append(f"ALTER TABLE {q(name)} ENABLE ROW LEVEL SECURITY")
        if t["forced"]:
            post.append(f"ALTER TABLE {q(name)} FORCE ROW LEVEL SECURITY")
    return pre, post


def bound_tables(conn, schema: str) -> list[str]:
    """Tables of the schema whose rows this login cannot all see: row-level security applies to it there."""
    return [r[0] for r in conn.execute(
        "SELECT c.relname FROM pg_class c WHERE c.relnamespace = %s AND c.relkind = 'r' AND row_security_active(c.oid) ORDER BY 1",
        (_ns(conn, schema),)).fetchall()]


def grants(conn, schema: str) -> list[str]:
    """Privileges given on the schema and what it holds. They are not carried: the manifest lists them instead."""
    ns = {"ns": _ns(conn, schema)}
    return [f"{what}: {acl}" for what, acl in conn.execute(
        "SELECT 'schema', nspacl::text FROM pg_namespace WHERE oid = %(ns)s AND nspacl IS NOT NULL "
        "UNION ALL SELECT c.relname::text, c.relacl::text FROM pg_class c WHERE c.relnamespace = %(ns)s AND c.relkind IN ('r', 'S') AND c.relacl IS NOT NULL "
        "UNION ALL SELECT c.relname || '.' || a.attname, a.attacl::text FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid "
        "WHERE c.relnamespace = %(ns)s AND c.relkind = 'r' AND a.attnum > 0 AND a.attacl IS NOT NULL "
        "UNION ALL SELECT 'default for new objects', d.defaclacl::text FROM pg_default_acl d WHERE d.defaclnamespace = %(ns)s ORDER BY 1, 2", ns).fetchall()]


# ----------------------------------------------------------------------------------------------- tenants and counts
def _slug(email: str | None) -> str | None:
    """The tenant an email's domain stands for (tenant.from_email, kept here so this module needs nothing else)."""
    if not email or "@" not in email:
        return None
    s = re.sub(r"[^a-z0-9]+", "-", email.rsplit("@", 1)[1].lower()).strip("-")
    return s[:60] or None


def find_tenants(conn, cat: dict, artifacts: Path | None, named: tuple[str, ...] = ()) -> list[str]:
    """Every tenant this module can find a name for. Completeness is not taken on trust: see _counts."""
    found = {DEFAULT_TENANT, *named}
    if artifacts is not None and (Path(artifacts) / "tenants").is_dir():
        found |= {p.name for p in (Path(artifacts) / "tenants").iterdir() if p.is_dir()}
    for name, t in cat["tables"].items():
        if t["bound"]:
            continue
        cols = {c["name"] for c in t["columns"]}
        for col in ("tenant", "tenant_id"):
            if col in cols:
                found |= {r[0] for r in conn.execute(f"SELECT DISTINCT {q(col)} FROM {q(name)} WHERE {q(col)} IS NOT NULL").fetchall()}
        if name == "users" and "email" in cols:
            found |= {s for (e,) in conn.execute(f"SELECT email FROM {q(name)}").fetchall() if (s := _slug(e))}
        if name == "tenants" and "id" in cols:                   # the register of tenants, where memberships are used
            found |= {r[0] for r in conn.execute(f"SELECT id FROM {q(name)}").fetchall()}
    return sorted(t for t in found if isinstance(t, str) and t)


def _counts(conn, schema: str, tables: list[str]) -> dict[str, dict]:
    """The database's own count of each table's rows, which row-level security does not bind, because the database
    takes it from the table itself. Two ways, and `exact` says whether either read the whole table:

    ANALYZE samples as many pages as the largest statistics target among the table's columns asks for (300 times
    that, and never fewer than 100) and counts every row on each of them. A table that fits is read whole.

    A larger table is counted by VACUUM with page skipping disabled, which visits every page. It is asked to leave
    indexes, the table's end and its TOAST table alone: the count is all that is wanted from it.

    Run this outside a transaction: VACUUM refuses to run inside one."""
    ns, out = _ns(conn, schema), {}

    def stats(t: str):
        return conn.execute(
            "SELECT c.relpages, c.reltuples, pg_has_role(c.relowner, 'USAGE'), "
            "greatest(100, 300 * coalesce((SELECT max(CASE WHEN a.attstattarget IS NULL OR a.attstattarget < 0 "
            "THEN current_setting('default_statistics_target')::int ELSE a.attstattarget END) "
            "FROM pg_attribute a WHERE a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped), 0)) "
            "FROM pg_class c WHERE c.relnamespace = %s AND c.relname = %s", (ns, t)).fetchone()
    for t in tables:
        conn.execute(f"ANALYZE {q(schema)}.{q(t)}")              # only the table's owner may: anyone else is skipped with a warning
        pages, rows, mine, sampled = stats(t)
        whole, by = pages <= sampled, "ANALYZE"
        if mine and not whole:
            conn.execute(f"VACUUM (DISABLE_PAGE_SKIPPING, INDEX_CLEANUP OFF, TRUNCATE OFF, PROCESS_TOAST OFF) {q(schema)}.{q(t)}")
            pages, rows, mine, _ = stats(t)
            whole, by = True, "VACUUM"
        out[t] = {"rows": int(rows), "pages": int(pages), "exact": bool(mine) and whole and 0 <= rows < EXACT_ROWS, "by": by}
    return out


def _tenant_policy(table: str, t: dict) -> None:
    """Refuse a table whose row-level security is not the tenant policy: this module would not know how to read it all.
    The tenant column is tenant_id, or tenant in the stores that came before the shared layer."""
    cols = {c["name"] for c in t["columns"]} & {"tenant_id", "tenant"}
    ok = cols and t["policies"] and all(
        p["permissive"] and "app.tenant" in (p["using"] or "") and any(re.search(rf"\b{c} = ", p["using"] or "") for c in cols)
        for p in t["policies"])
    if not ok:
        raise BackupError(f"table {table} has row-level security that is not the tenant policy (tenant_id = app.tenant), so this "
                          "backup cannot tell how to read all of it. Use pg_dump with a role that row-level security does not bind.")


# ----------------------------------------------------------------------------------------------- dump
def _private(path: Path):
    """A new file only its owner can read: it will hold every tenant's rows."""
    return os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb")


def _discard(out: Path) -> None:
    """Remove what a failed dump wrote, so nothing in the folder looks like a backup or holds rows."""
    for p in sorted(Path(out).rglob("*"), reverse=True):
        p.unlink() if p.is_file() else p.rmdir()


def dump(out: Path, url: str | None = None, schema: str | None = None, artifacts: Path | None = None,
         tenants: tuple[str, ...] = (), allow_unverified: bool = False) -> dict:
    """Write a backup of the schema into the folder `out` (made new; one that holds files is refused). Returns the
    manifest. Whatever stops it, nothing it wrote is left behind."""
    schema, out = _schema(schema), Path(out)
    for t in tenants:
        if not _TENANT.match(t):
            raise BackupError(f"not a tenant id: {t!r}")
    if out.exists() and any(out.iterdir()):
        raise BackupError(f"{out} already holds files: give a new folder, so a backup is never mixed with an older one")
    try:
        return _dump(out, url, schema, artifacts, tuple(tenants), allow_unverified)
    except BaseException:
        _discard(out)
        raise


def _dump(out: Path, url: str | None, schema: str, artifacts: Path | None, tenants: tuple[str, ...], allow_unverified: bool) -> dict:
    with _connect(url) as conn:
        if _ns(conn, schema) is None:
            raise BackupError(f"there is no schema {schema} in this database")
        other = unsupported(conn, schema)
        if other:
            raise BackupError(f"schema {schema} holds things this backup cannot write out again ({'; '.join(other)}). "
                              "Use pg_dump with a role that row-level security does not bind.")
        bound = bound_tables(conn, schema)
        before = _counts(conn, schema, bound)
        for folder in (out, out / "data"):
            folder.mkdir(parents=True, exist_ok=True)
            os.chmod(folder, 0o700)
        with conn.transaction():
            conn.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")        # one moment for every table and tenant
            conn.execute(f"SET LOCAL search_path TO {q(schema)}")
            cat = catalog(conn, schema)
            who = find_tenants(conn, cat, artifacts, tenants)
            reading = who + [UNASSIGNED] if UNASSIGNED not in who else who      # rows no workspace owns are backed up too
            tables = {}
            for name, t in cat["tables"].items():
                if t["bound"]:
                    _tenant_policy(name, t)
                cols = ", ".join(q(c["name"]) for c in t["columns"])
                digest, total = hashlib.sha256(), 0
                per_tenant = {} if t["bound"] else None             # a table read whole has no tenant-by-tenant count
                with _private(out / "data" / f"{name}.copy") as f:
                    for tenant in (reading if t["bound"] else [None]):
                        if tenant is not None:
                            conn.execute("SELECT set_config('app.tenant', %s, true)", (tenant,))
                        rows = 0
                        with conn.cursor().copy(f"COPY (SELECT {cols} FROM {q(name)}) TO STDOUT") as copy:
                            for chunk in copy:
                                chunk = bytes(chunk)
                                rows += chunk.count(b"\n")          # one line a row: a newline inside a value is written \n
                                digest.update(chunk)
                                f.write(chunk)
                        total += rows
                        if tenant is not None and rows:
                            per_tenant[tenant] = rows
                tables[name] = {"columns": [c["name"] for c in t["columns"]], "rows": total, "per_tenant": per_tenant,
                                "sha256": digest.hexdigest(), "bound": t["bound"]}
            conn.execute("SELECT set_config('app.tenant', '', true)")
            sequences = {s: dict(zip(("last_value", "is_called"), conn.execute(f"SELECT last_value, is_called FROM {q(s)}").fetchone()))
                         for s in cat["sequences"]}
            server = conn.execute("SHOW server_version").fetchone()[0]
            given = grants(conn, schema)
        after = _counts(conn, schema, bound)
    if UNASSIGNED not in who and any(UNASSIGNED in (t["per_tenant"] or {}) for t in tables.values()):
        who = sorted(who + [UNASSIGNED])

    unverified, short = [], []
    for name, t in tables.items():
        if not t["bound"]:
            t["checked"] = "row-level security does not bind this login here: the table was read whole"
            continue
        b, a = before[name], after[name]
        if not (b["exact"] and a["exact"]):
            t["checked"] = (f"NOT CHECKED: the database could not count this table exactly for this login (it holds more than "
                            f"{EXACT_ROWS:,} rows, or this login does not own it); {t['rows']} rows were read")
        elif b["rows"] != a["rows"]:
            t["checked"] = (f"NOT CHECKED: the table changed while the backup ran (the database counted {b['rows']} rows before "
                            f"and {a['rows']} after; {t['rows']} were read). Run the backup again at a quiet moment")
        elif t["rows"] != a["rows"]:
            short.append(f"{name} holds {a['rows']} rows but {t['rows']} were read")
            continue
        else:
            t["checked"] = f"the database counts {a['rows']} rows in this table, and {t['rows']} were read"
            continue
        unverified.append(name)
    if short:
        raise BackupError(f"rows were left out: {'; '.join(short)}. The tenants read were {', '.join(who)}. A tenant is missing "
                          "from that list (name it with --tenant), or rows were added and removed while the backup ran (run it "
                          "again at a quiet moment). Or use pg_dump with a role that row-level security does not bind. "
                          "Nothing was kept.")
    if unverified and not allow_unverified:
        why = "; ".join(f"{n}: {tables[n]['checked']}" for n in unverified)
        raise BackupError(f"the backup could not show that it holds every tenant's rows ({why}). Nothing was kept. "
                          "Use --allow-unverified to keep such a backup; its manifest says which tables were not checked.")
    manifest = {"format": FORMAT, "taken_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "server_version": server,
                "schema": schema, "tenants": who, "tables": tables, "sequences": sequences, "not_checked": unverified,
                "not_carried": given, "catalog": shape(cat), "fingerprint": fingerprint(cat)}
    with _private(out / "restore.sql") as f:
        f.write(_by_hand(manifest).encode())
    with _private(out / "manifest.json") as f:                   # last: a folder without it is not a backup
        f.write((json.dumps(manifest, indent=1, sort_keys=True) + "\n").encode())
    return manifest


def _by_hand(m: dict) -> str:
    """The restore as a psql script. Nothing in this module reads it back."""
    pre, post = statements(m["catalog"])
    lines = ["-- Made by codingict.backup: the same restore by hand, for a day that module cannot be used.",
             "-- From this folder:  psql -v ON_ERROR_STOP=1 --single-transaction -f restore.sql \"$DATABASE_URL\"",
             "-- It makes the schema new and stops if the schema is already there. It checks nothing, so prefer",
             "--   python -m codingict.backup restore --in <this folder>",
             f"-- Backup of schema {m['schema']} taken {m['taken_at']}: {len(m['tables'])} tables, "
             f"{sum(t['rows'] for t in m['tables'].values())} rows.",
             "SET client_encoding TO 'UTF8';", f"CREATE SCHEMA {q(m['schema'])};", f"SET search_path TO {q(m['schema'])};"]
    lines += [s + ";" for s in pre]
    lines += [f"\\copy {q(name)} ({', '.join(q(c) for c in t['columns'])}) FROM 'data/{name}.copy'" for name, t in m["tables"].items()]
    lines += [f"SELECT setval({_lit(q(name))}::regclass, {int(s['last_value'])}, {'true' if s['is_called'] else 'false'});"
              for name, s in m["sequences"].items()]
    return "\n".join(lines + [s + ";" for s in post]) + "\n"


# ----------------------------------------------------------------------------------------------- restore
def read_manifest(folder: Path) -> dict:
    """The manifest, after checking that it is whole and that every data file is there, unchanged and as long as it
    says. Nothing here touches a database."""
    folder = Path(folder)
    try:
        m = json.loads((folder / "manifest.json").read_text())
    except (OSError, ValueError) as e:
        raise BackupError(f"{folder} is not a backup made by this module: {e}") from None
    if not isinstance(m, dict) or m.get("format") != FORMAT:
        raise BackupError(f"this backup has format {m.get('format') if isinstance(m, dict) else None!r}; this version reads format {FORMAT}")
    try:
        if fingerprint(m["catalog"]) != m["fingerprint"] or set(m["tables"]) != set(m["catalog"]["tables"]) \
                or set(m["sequences"]) != set(m["catalog"]["sequences"]):
            raise BackupError("the manifest was changed after the backup was made (its description of the schema does not "
                              "match its own fingerprint). Nothing was restored.")
        for name, t in m["tables"].items():
            if not _TABLE.match(name):                                # the name becomes a file name below
                raise BackupError(f"unexpected table name in the manifest: {name!r}")
            if t["columns"] != [c["name"] for c in m["catalog"]["tables"][name]["columns"]]:
                raise BackupError(f"the manifest lists other columns for {name} than its description of the schema. Nothing was restored.")
            path = folder / "data" / f"{name}.copy"
            digest, rows = hashlib.sha256(), 0
            try:
                with path.open("rb") as f:
                    for chunk in iter(lambda: f.read(1 << 20), b""):
                        digest.update(chunk)
                        rows += chunk.count(b"\n")
            except OSError:
                raise BackupError(f"the backup is missing {path.name}") from None
            if digest.hexdigest() != t["sha256"] or rows != t["rows"]:
                raise BackupError(f"{path.name} is not what the manifest describes (it was changed or cut short). Nothing was restored.")
    except (KeyError, TypeError, AttributeError) as e:
        raise BackupError(f"the manifest in {folder} is not complete ({type(e).__name__}: {e})") from None
    return m


def restore(folder: Path, url: str | None = None, schema: str | None = None, replace: bool = False) -> dict:
    """Put a backup back, in one transaction. `schema` defaults to the one the backup was taken from. A schema that
    already holds tables is only replaced when `replace` is set."""
    folder = Path(folder)
    m = read_manifest(folder)                       # every file is checked before the database is touched
    here = (os.environ.get("CODINGICT_DB_SCHEMA") or "").strip().lower()
    if schema is None and here and here != m["schema"]:
        raise BackupError(f"the backup is of schema {m['schema']}, and CODINGICT_DB_SCHEMA here is {here}. Say which schema to "
                          "restore into with --schema.")
    schema = _schema(schema or m["schema"])
    pre, post = statements(m["catalog"])
    try:
        with _connect(url) as conn, conn.transaction():
            conn.execute(f"SET LOCAL lock_timeout = {_lit(LOCK_WAIT)}")
            ns = _ns(conn, schema)
            if ns is not None:
                holds = conn.execute("SELECT count(*) FROM pg_class WHERE relnamespace = %s AND relkind IN ('r', 'S', 'v', 'm', 'p')", (ns,)).fetchone()[0]
                if holds and not replace:
                    raise BackupError(f"schema {schema} already holds {holds} tables or sequences. Restoring replaces all of it: "
                                      "say so with --replace (and stop the application first).")
                conn.execute(f"DROP SCHEMA {q(schema)} CASCADE")
            conn.execute(f"CREATE SCHEMA {q(schema)}")
            conn.execute(f"SET LOCAL search_path TO {q(schema)}")
            for sql in pre:
                conn.execute(sql, binary=True)              # asked for this way, the server accepts one statement, never two
            for name, t in m["tables"].items():
                cols = ", ".join(q(c) for c in t["columns"])
                cur = conn.cursor()
                with (folder / "data" / f"{name}.copy").open("rb") as f, cur.copy(f"COPY {q(name)} ({cols}) FROM STDIN") as copy:
                    for chunk in iter(lambda: f.read(1 << 20), b""):
                        copy.write(chunk)
                if cur.rowcount != t["rows"]:                    # counted now: row-level security is not on yet
                    raise BackupError(f"table {name} took {cur.rowcount} rows where the backup counts {t['rows']}. Nothing was restored.")
            for name, s in m["sequences"].items():
                conn.execute("SELECT setval(%s::regclass, %s, %s)", (q(name), int(s["last_value"]), bool(s["is_called"])))
            for sql in post:
                conn.execute(sql, binary=True)
            made = catalog(conn, schema)
            if fingerprint(made) != m["fingerprint"]:
                diff = differences(m["catalog"], shape(made))
                raise BackupError("the schema that was made is not the one the backup describes ("
                                  + "; ".join(diff[:6]) + (f"; and {len(diff) - 6} more" if len(diff) > 6 else "")
                                  + "). Nothing was restored. A server of another major version can describe the same schema in "
                                  "other words: if that is the only difference, restore by hand with the backup's restore.sql.")
            for name, t in m["tables"].items():                       # and each tenant finds its own rows under the policies
                if not (made["tables"][name]["bound"] and t["per_tenant"] is not None):
                    continue                                          # nothing to compare: the backup or this login reads the table whole
                got = {}
                for tenant in t["per_tenant"]:
                    conn.execute("SELECT set_config('app.tenant', %s, true)", (tenant,))
                    got[tenant] = conn.execute(f"SELECT count(*) FROM {q(name)}").fetchone()[0]
                conn.execute("SELECT set_config('app.tenant', '', true)")
                if got != t["per_tenant"]:
                    raise BackupError(f"table {name} does not give each tenant the rows the backup counts. Nothing was restored.")
            server = conn.execute("SHOW server_version").fetchone()[0]
    except _database_errors() as e:
        waiting = type(e).__name__ == "LockNotAvailable"
        raise BackupError(("the tables to replace were in use for more than " + LOCK_WAIT + ": stop the application first. "
                           if waiting else f"the database refused a step of the restore ({str(e).strip().splitlines()[0]}). ")
                          + "Nothing was restored.") from None
    return {"schema": schema, "tables": len(m["tables"]), "rows": sum(t["rows"] for t in m["tables"].values()),
            "tenants": m["tenants"], "taken_at": m["taken_at"], "not_checked": m.get("not_checked") or [],
            "not_carried": m.get("not_carried") or [], "server_version": server, "backup_server_version": m.get("server_version")}


# ----------------------------------------------------------------------------------------------- command line
def _notes(m: dict) -> list[str]:
    out = [f"  not checked for missing tenants: {name}" for name in m.get("not_checked") or []]
    if m.get("not_carried"):
        out.append(f"  {len(m['not_carried'])} grant(s) are not in the backup; give them again after a restore: " + "; ".join(m["not_carried"][:5]))
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m codingict.backup", description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    d = sub.add_parser("dump", help="write a backup folder")
    d.add_argument("--out", required=True)
    d.add_argument("--tenant", action="append", default=[], help="a tenant to read as well as those found (repeatable)")
    d.add_argument("--allow-unverified", action="store_true")
    c = sub.add_parser("check", help="check a backup folder against its manifest, without a database")
    c.add_argument("--in", dest="folder", required=True)
    r = sub.add_parser("restore", help="put a backup folder back")
    r.add_argument("--in", dest="folder", required=True)
    r.add_argument("--replace", action="store_true", help="replace the schema if it already holds tables")
    r.add_argument("--schema", help="restore into this schema (default: the one the backup was taken from)")
    sub.add_parser("bound", help=f"exit 0 when row-level security binds this login, {NOT_BOUND} when it does not")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "bound":
            with _connect(None) as conn:
                tables = bound_tables(conn, _schema())
            print(f"row-level security binds this login on {len(tables)} table(s)" if tables else "row-level security does not bind this login")
            return 0 if tables else NOT_BOUND
        if a.cmd == "dump":
            art = os.environ.get("CODINGICT_ARTIFACTS") or os.environ.get("ARTIFACTS")
            m = dump(Path(a.out), artifacts=Path(art) if art else None, tenants=tuple(a.tenant), allow_unverified=a.allow_unverified)
            print(f"{len(m['tables'])} tables, {sum(t['rows'] for t in m['tables'].values())} rows, tenants: {', '.join(m['tenants'])}")
            print("every tenant table was checked against the database's own count" if not m["not_checked"]
                  else f"{len(m['not_checked'])} table(s) were NOT checked for missing tenants")
            print("\n".join(_notes(m)), end="\n" if _notes(m) else "")
            return 0
        if a.cmd == "check":
            m = read_manifest(Path(a.folder))
            print(f"backup of schema {m['schema']} taken {m['taken_at']}: {len(m['tables'])} tables, "
                  f"{sum(t['rows'] for t in m['tables'].values())} rows, tenants: {', '.join(m['tenants'])}; every file matches the manifest")
            print("\n".join(_notes(m)), end="\n" if _notes(m) else "")
            return 0
        out = restore(Path(a.folder), schema=a.schema, replace=a.replace)
        print(f"restored {out['tables']} tables, {out['rows']} rows into schema {out['schema']} (backup taken {out['taken_at']})")
        print("\n".join(_notes(out)), end="\n" if _notes(out) else "")
        return 0
    except BackupError as e:
        print(f"FAILED: {e}", file=sys.stderr)
        return 2
    except _database_errors() as e:
        print(f"FAILED: the database refused: {str(e).strip().splitlines()[0]}", file=sys.stderr)
        return 2
    except OSError as e:                                # a folder that cannot be written, a full disk
        print(f"FAILED: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
