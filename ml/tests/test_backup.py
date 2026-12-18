"""A database backup the application's own login can take (codingict/backup.py), and its restore.

pg_dump refuses with that login, because row-level security hides every tenant's rows from it. The backup reads the
tables tenant by tenant, proves from the database's own count that no tenant was left out, and restores in one
transaction that checks itself before it commits. All but the first test need PostgreSQL (the CI job `ml-postgres`).
"""
from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from codingict import backup, db
from codingict.backup import BackupError
from codingict.integrations import Integrations
from codingict.outbox import Outbox
from codingict.tpa import Claims

APP = os.environ.get("DATABASE_URL")
ADMIN = os.environ.get("DATABASE_ADMIN_URL")
postgres = pytest.mark.skipif(not APP, reason="needs PostgreSQL (DATABASE_URL)")
unbound = pytest.mark.skipif(not (APP and ADMIN), reason="needs a second login that row-level security does not bind (DATABASE_ADMIN_URL)")
ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "scripts"
POLICY = json.loads((ROOT / "data/policies/demo-policy-1.json").read_text())
MODELS = ROOT / "artifacts" / "models"
AWKWARD = "two\nlines\tand a tab, a back\\slash, a \\N, a carriage\rreturn and स्वास्थ्य"


def test_without_a_database_it_says_so_and_changes_nothing(tmp_path, monkeypatch, capsys):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert backup.main(["bound"]) == 2 and "DATABASE_URL is not set" in capsys.readouterr().err
    assert backup.main(["dump", "--out", str(tmp_path / "b")]) == 2 and not (tmp_path / "b").exists()
    assert backup.main(["restore", "--in", str(tmp_path)]) == 2 and "is not a backup made by this module" in capsys.readouterr().err
    assert backup.main(["check", "--in", str(tmp_path)]) == 2
    (tmp_path / "manifest.json").write_text(json.dumps({"format": backup.FORMAT, "tables": {}}))
    with pytest.raises(BackupError) as e:
        backup.read_manifest(tmp_path)                      # a manifest with parts missing is refused, not half read
    assert "not complete" in str(e.value)


# ------------------------------------------------------------------------------------------------ PostgreSQL
def _sql(sql: str, params: tuple | None = None, url: str | None = None, tenant: str | None = None):
    import psycopg
    with psycopg.connect(url or APP, autocommit=True) as c:
        c.execute(f'SET search_path TO "{db.db_schema()}"')
        if tenant is not None:
            c.execute("SELECT set_config('app.tenant', %s, false)", (tenant,))
        cur = c.execute(sql, params)
        return cur.fetchall() if cur.description else []


def _claim(root: Path, patient: str) -> dict:
    return Claims(root / "tpa.sqlite").request("hospital@example.test", patient, "Demo Hospital (fictional)", POLICY,
                                                "demo-policy-1", "fever", 30000.0, 3)


@pytest.fixture()
def three(tmp_path):
    """The shared workspace and two tenants, each with claims, a key for a sending system and (shared only) a claim
    waiting in the billing outbox. Returns the artifacts folder."""
    art = tmp_path / "artifacts"
    for name, n in (("alpha", 3), ("beta", 1)):
        root = art / "tenants" / name
        root.mkdir(parents=True)
        for i in range(n):
            _claim(root, f"Patient {name} {i}")
        Integrations(root).create(f"{name} HIS", "admin@x.test")
    _claim(art, "Patient shared")
    Outbox(art / "outbox.sqlite").enqueue({"encounter_id": "enc-1", "icd10": [{"code": "I10"}]}, "https://claims.example/hook", "human")
    return art


def _ledger() -> None:
    """A table of the plain kind: no row-level security, a serial id (so a sequence it owns), an index and comments."""
    for sql in ("CREATE TABLE ledger (id bigserial PRIMARY KEY, note text NOT NULL DEFAULT 'none', at double precision)",
                "CREATE INDEX ledger_note ON ledger (note) WHERE at IS NOT NULL",
                "COMMENT ON TABLE ledger IS 'kept by hand; it''s not a tenant table'",
                "COMMENT ON COLUMN ledger.note IS 'free text'"):
        _sql(sql)
    # values that a text export has to escape: a line break, a tab, a backslash, and \N, which is how it writes "no value"
    _sql("INSERT INTO ledger (note, at) VALUES ('first', 1.5), (%s, NULL), ('', 3)", (AWKWARD,))


def _everything(url: str) -> dict:
    """Every row of every table, read by a login that row-level security does not bind."""
    tables = [r[0] for r in _sql("SELECT c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                                 "WHERE n.nspname = %s AND c.relkind = 'r' ORDER BY 1", (db.db_schema(),), url=url)]
    return {t: sorted(str(r) for r in _sql(f'SELECT * FROM "{t}"', url=url)) for t in tables}


def _lines(folder: Path) -> dict:
    """The rows a backup holds, table by table, in an order that does not depend on how they were read."""
    return {p.stem: sorted(p.read_bytes().splitlines()) for p in sorted((folder / "data").glob("*.copy"))}


def _backed_up(out: Path, artifacts: Path) -> Path:
    backup.dump(out, artifacts=artifacts)
    return out


def _reseal(folder: Path, change) -> None:
    """Change the manifest and give it a fingerprint that matches again, as someone who knows the format could."""
    m = json.loads((folder / "manifest.json").read_text())
    change(m)
    m["fingerprint"] = backup.fingerprint(m["catalog"])
    (folder / "manifest.json").write_text(json.dumps(m))


@postgres
def test_pg_dump_cannot_read_the_tables_with_this_login_and_the_backup_reads_every_tenant(three, tmp_path):
    assert _sql("SELECT count(*) FROM tpa_claims")[0][0] == 0            # no tenant named: this login sees nothing
    assert backup.main(["bound"]) == 0
    if shutil.which("pg_dump"):
        r = subprocess.run(["pg_dump", "--schema", db.db_schema(), "--format=custom", "--file", str(tmp_path / "x.dump"), APP],
                           capture_output=True, text=True)
        if "server version mismatch" not in r.stderr:
            assert r.returncode != 0 and "row-level security" in r.stderr
    m = backup.dump(tmp_path / "backup", artifacts=three)
    assert m["tenants"] == ["alpha", "beta", "default"] and m["not_checked"] == [] and m["not_carried"] == []
    claims = m["tables"]["tpa_claims"]
    assert claims["per_tenant"] == {"alpha": 3, "beta": 1, "default": 1} and claims["rows"] == 5
    assert claims["checked"] == "the database counts 5 rows in this table, and 5 were read"
    assert m["tables"]["integration_keys"]["per_tenant"] == {"alpha": 1, "beta": 1}
    assert m["tables"]["billing_outbox"]["per_tenant"] == {"default": 1}
    lines = (tmp_path / "backup" / "data" / "tpa_claims.copy").read_text().splitlines()
    assert len(lines) == 5 and sum("Patient alpha" in line for line in lines) == 3
    assert not any(k in json.dumps(m) for k in ("Patient", "cik_"))     # the manifest counts rows; it holds none
    files = [p for p in (tmp_path / "backup").rglob("*") if p.is_file()]
    assert {"manifest.json", "restore.sql", "tpa_claims.copy"} <= {p.name for p in files}
    assert {stat.S_IMODE(p.stat().st_mode) for p in files} == {0o600}   # every tenant's rows: for the owner only
    assert stat.S_IMODE((tmp_path / "backup" / "data").stat().st_mode) == 0o700


@unbound
def test_tenant_by_tenant_it_reads_exactly_the_rows_an_unbound_login_reads(three, tmp_path, monkeypatch):
    mine = backup.dump(tmp_path / "app", artifacts=three)
    whole = backup.dump(tmp_path / "admin", url=ADMIN)                   # a superuser needs no tenant named: it reads each table whole
    assert all(t["per_tenant"] is None and not t["bound"] for t in whole["tables"].values())
    assert _lines(tmp_path / "app") == _lines(tmp_path / "admin") and whole["fingerprint"] == mine["fingerprint"]
    assert sum(t["rows"] for t in mine["tables"].values()) == sum(t["rows"] for t in whole["tables"].values()) > 10
    monkeypatch.setenv("DATABASE_URL", ADMIN)
    assert backup.main(["bound"]) == backup.NOT_BOUND == 3               # the backup script reads this to keep pg_dump for such a login
    monkeypatch.setenv("DATABASE_URL", APP)
    _sql(f'DROP SCHEMA "{db.db_schema()}" CASCADE')
    backup.restore(tmp_path / "admin")                                   # and a backup taken that way restores with the application's login
    assert _sql("SELECT count(*) FROM tpa_claims", tenant="alpha")[0][0] == 3 and _sql("SELECT count(*) FROM tpa_claims")[0][0] == 0
    assert _lines(_backed_up(tmp_path / "after", three)) == _lines(tmp_path / "app")


@postgres
def test_values_come_back_exactly_whatever_the_login_is_set_to(three, tmp_path):
    """A login can be set to print dates day-first, or numbers with fewer digits than they hold. A backup written that
    way would read back wrong, or not at all. The backup sets its own session, as pg_dump does."""
    import datetime as dt
    import uuid
    from decimal import Decimal
    from urllib.parse import quote

    from psycopg.types.json import Jsonb
    _sql("CREATE TABLE kinds (id integer PRIMARY KEY, f double precision, r real, n numeric(20, 6), d date, ts timestamptz, t timestamp, "
         "i interval, b boolean, raw bytea, j jsonb, tags text[], u uuid)")
    full = (1, 0.1 + 0.2, 1.1, Decimal("12345678901234.567891"), dt.date(2026, 12, 5),
            dt.datetime(2026, 12, 5, 23, 59, 59, 123456, tzinfo=dt.timezone.utc), dt.datetime(2026, 3, 4, 5, 6, 7),
            dt.timedelta(days=400, hours=2, minutes=3, seconds=4, microseconds=500000), True, bytes(range(256)),
            Jsonb({"a": [1, None, AWKWARD]}), ["a,b", "c d", None, "", "{x}", '"q"'], uuid.UUID(int=7))
    marks = ", ".join(["%s"] * len(full))
    _sql(f"INSERT INTO kinds VALUES ({marks})", full)
    _sql(f"INSERT INTO kinds VALUES ({marks})", (2, 1797619123.1234567, float("inf")) + (None,) * (len(full) - 3))
    kept = _sql("SELECT * FROM kinds ORDER BY id")
    assert kept[0][1] == 0.30000000000000004 and kept[0][4] == dt.date(2026, 12, 5) and kept[1][3:] == (None,) * (len(full) - 3)

    options = "-c extra_float_digits=0 -c datestyle=SQL,DMY -c intervalstyle=sql_standard -c timezone=Asia/Kolkata -c bytea_output=escape"
    odd = APP + ("&" if "?" in APP else "?") + "options=" + quote(options)
    assert _sql("SELECT f::text, d::text FROM kinds WHERE id = 1", url=odd) == [("0.3", "05/12/2026")]      # how this login prints them
    backup.dump(tmp_path / "backup", url=odd, artifacts=three)
    _sql(f'DROP SCHEMA "{db.db_schema()}" CASCADE')
    backup.restore(tmp_path / "backup")
    assert _sql("SELECT * FROM kinds ORDER BY id") == kept


@postgres
def test_a_tenant_nobody_named_stops_the_backup(three, tmp_path):
    elsewhere = tmp_path / "another-disk" / "tenants" / "ghost"          # rows in the database, no folder under the artifacts
    elsewhere.mkdir(parents=True)
    _claim(elsewhere, "Patient ghost")
    with pytest.raises(BackupError) as e:
        backup.dump(tmp_path / "backup", artifacts=three)
    assert "tpa_claims holds 6 rows but 5 were read" in str(e.value) and "tpa_events holds 6 rows but 5 were read" in str(e.value)
    assert "The tenants read were alpha, beta, default" in str(e.value) and "--tenant" in str(e.value)
    assert not list((tmp_path / "backup").rglob("*"))                   # nothing that could pass for a backup, and no rows, are left
    m = backup.dump(tmp_path / "backup", artifacts=three, tenants=("ghost",))
    assert m["tables"]["tpa_claims"]["per_tenant"] == {"alpha": 3, "beta": 1, "default": 1, "ghost": 1} and m["not_checked"] == []
    with pytest.raises(BackupError) as e:
        backup.dump(tmp_path / "backup", artifacts=three, tenants=("ghost",))        # never into a folder that holds one already
    assert "already holds files" in str(e.value) and backup.read_manifest(tmp_path / "backup")["fingerprint"] == m["fingerprint"]
    with pytest.raises(BackupError) as e:
        backup.dump(tmp_path / "other", artifacts=three, tenants=("ghost", "Not A Tenant"))
    assert "not a tenant id" in str(e.value) and not (tmp_path / "other").exists()
    # Where memberships are used, the register of tenants names it, and nobody has to.
    _sql("CREATE TABLE tenants (id text PRIMARY KEY, name text NOT NULL, status text NOT NULL)")
    _sql("INSERT INTO tenants VALUES ('ghost', 'Ghost Clinic (fictional)', 'active')")
    assert backup.dump(tmp_path / "other", artifacts=three)["tables"]["tpa_claims"]["per_tenant"]["ghost"] == 1


@postgres
def test_every_table_is_read_at_the_same_moment(three, tmp_path, monkeypatch):
    """A claim that arrives while the backup runs is in none of its tables, not in some. And because the tables then
    hold more rows than were read, the backup is not called checked."""
    policy_ok = backup._tenant_policy

    def a_claim_arrives(table, t):
        if table == "tpa_events":                            # tpa_claims has just been read; its events come next
            _claim(three, "Patient who arrived during the backup")
        return policy_ok(table, t)
    monkeypatch.setattr(backup, "_tenant_policy", a_claim_arrives)
    m = backup.dump(tmp_path / "backup", artifacts=three, allow_unverified=True)
    assert m["tables"]["tpa_claims"]["rows"] == 5 and m["tables"]["tpa_events"]["rows"] == 5
    assert b"arrived during" not in b"".join(p.read_bytes() for p in (tmp_path / "backup" / "data").glob("*.copy"))
    assert {"tpa_claims", "tpa_events"} <= set(m["not_checked"])
    assert "counted 5 rows before and 6 after; 5 were read" in m["tables"]["tpa_events"]["checked"]
    assert _sql("SELECT count(*) FROM tpa_claims", tenant="default")[0][0] == 2          # it did arrive


@postgres
def test_restore_brings_back_every_row_the_tables_and_row_level_security(three, tmp_path):
    _ledger()
    kept = _sql("SELECT id, note, at FROM ledger ORDER BY id")
    m = backup.dump(tmp_path / "backup", artifacts=three)
    assert m["sequences"] == {"ledger_id_seq": {"last_value": 3, "is_called": True}} and m["tables"]["ledger"]["per_tenant"] is None
    before = _everything(ADMIN) if ADMIN else None
    alpha = [c["id"] for c in Claims(three / "tenants" / "alpha" / "tpa.sqlite").list()]
    _sql(f'DROP SCHEMA "{db.db_schema()}" CASCADE')
    out = backup.restore(tmp_path / "backup")
    assert out["tables"] == len(m["tables"]) and out["rows"] == sum(t["rows"] for t in m["tables"].values()) and out["not_checked"] == []
    if before is not None:
        assert _everything(ADMIN) == before
    assert _sql("SELECT count(*) FROM tpa_claims")[0][0] == 0            # row-level security is back on, and forced
    assert _sql("SELECT count(*) FROM tpa_claims", tenant="alpha")[0][0] == 3
    forced = _sql("SELECT bool_and(c.relrowsecurity AND c.relforcerowsecurity) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
                  "WHERE n.nspname = %s AND c.relname IN ('tpa_claims', 'tpa_events', 'integration_keys', 'billing_outbox')", (db.db_schema(),))
    assert forced[0][0] is True
    again = Claims(three / "tenants" / "alpha" / "tpa.sqlite")           # the application carries on from it
    assert [c["id"] for c in again.list()] == alpha
    assert again.approve(alpha[0], "desk@tpa.example", 20000)["state"] == "approved"
    assert backup.dump(tmp_path / "second", artifacts=three)["fingerprint"] == m["fingerprint"]
    assert _sql("SELECT id, note, at FROM ledger ORDER BY id") == kept and kept[1] == (2, AWKWARD, None) and kept[2] == (3, "", 3.0)
    assert _sql("INSERT INTO ledger (note) VALUES ('next') RETURNING id")[0][0] == 4          # the sequence goes on where it was
    assert _sql("SELECT pg_get_serial_sequence('ledger', 'id') IS NOT NULL, obj_description('ledger'::regclass), col_description('ledger'::regclass, 2)") \
        == [(True, "kept by hand; it's not a tenant table", "free text")]
    assert _sql("SELECT indexdef FROM pg_indexes WHERE schemaname = %s AND indexname = 'ledger_note'", (db.db_schema(),))[0][0].endswith("WHERE (at IS NOT NULL)")


@postgres
def test_restore_replaces_a_schema_only_when_told_and_is_all_or_nothing(three, tmp_path, monkeypatch):
    backup.dump(tmp_path / "backup", artifacts=three)
    later = _claim(three, "Patient added after the backup")
    with pytest.raises(BackupError) as e:
        backup.restore(tmp_path / "backup")
    assert "--replace" in str(e.value) and _sql("SELECT count(*) FROM tpa_claims", tenant="default")[0][0] == 2

    real = backup.statements                                             # a restore that would leave the tables open to every tenant
    monkeypatch.setattr(backup, "statements", lambda cat: (real(cat)[0], [s for s in real(cat)[1] if "ENABLE ROW LEVEL SECURITY" not in s]))
    with pytest.raises(BackupError) as e:
        backup.restore(tmp_path / "backup", replace=True)
    assert "not the one the backup describes" in str(e.value) and "row_security: the backup has True, the database made False" in str(e.value)
    assert Claims(three / "tpa.sqlite").get(later["id"])["patient"] == "Patient added after the backup"   # nothing was replaced
    monkeypatch.setattr(backup, "statements", real)

    def moved(m):                                                        # the same rows in all, but not each tenant's own
        m["tables"]["tpa_claims"]["per_tenant"] = {"alpha": 2, "beta": 2, "default": 1}
    good = (tmp_path / "backup" / "manifest.json").read_text()
    _reseal(tmp_path / "backup", moved)
    with pytest.raises(BackupError) as e:
        backup.restore(tmp_path / "backup", replace=True)
    assert "tpa_claims does not give each tenant the rows the backup counts" in str(e.value)
    (tmp_path / "backup" / "manifest.json").write_text(good)

    read = backup.read_manifest                                          # a table that takes fewer rows than the backup counts

    def one_more(folder):
        m = read(folder)
        m["tables"]["tpa_events"]["rows"] += 1
        return m
    monkeypatch.setattr(backup, "read_manifest", one_more)
    with pytest.raises(BackupError) as e:
        backup.restore(tmp_path / "backup", replace=True)
    assert "tpa_events took" in str(e.value) and "Nothing was restored" in str(e.value)
    monkeypatch.setattr(backup, "read_manifest", read)
    assert Claims(three / "tpa.sqlite").get(later["id"])["patient"] == "Patient added after the backup"   # still nothing replaced

    backup.restore(tmp_path / "backup", replace=True)
    with pytest.raises(LookupError):
        Claims(three / "tpa.sqlite").get(later["id"])                    # the schema is the backup's again
    assert _sql("SELECT count(*) FROM tpa_claims", tenant="default")[0][0] == 1


@postgres
def test_a_changed_or_missing_file_is_refused_before_the_database_is_touched(three, tmp_path, capsys):
    backup.dump(tmp_path / "backup", artifacts=three)
    assert backup.main(["check", "--in", str(tmp_path / "backup")]) == 0 and "every file matches the manifest" in capsys.readouterr().out
    manifest = tmp_path / "backup" / "manifest.json"
    good = manifest.read_text()
    changed = json.loads(good)
    changed["catalog"]["tables"]["tpa_claims"]["forced"] = False         # the description of the schema, without its fingerprint
    manifest.write_text(json.dumps(changed))
    with pytest.raises(BackupError) as e:
        backup.restore(tmp_path / "backup", replace=True)
    assert "the manifest was changed" in str(e.value)
    manifest.write_text(good)

    def swapped(m):                                                      # the rows would land in each other's columns
        cols = m["tables"]["tpa_claims"]["columns"]
        cols[0], cols[1] = cols[1], cols[0]
    _reseal(tmp_path / "backup", swapped)
    with pytest.raises(BackupError) as e:
        backup.restore(tmp_path / "backup", replace=True)
    assert "lists other columns for tpa_claims" in str(e.value)
    manifest.write_text(good)

    data = tmp_path / "backup" / "data" / "tpa_claims.copy"
    original = data.read_bytes()
    for other in (original + b"x", original.replace(b"Patient alpha 0", b"Patient omega 0"), original[: len(original) // 2]):
        data.write_bytes(other)
        with pytest.raises(BackupError) as e:
            backup.restore(tmp_path / "backup", replace=True)
        assert "not what the manifest describes" in str(e.value)
    assert backup.main(["check", "--in", str(tmp_path / "backup")]) == 2
    data.unlink()
    with pytest.raises(BackupError):
        backup.restore(tmp_path / "backup", replace=True)
    assert _sql("SELECT count(*) FROM tpa_claims", tenant="alpha")[0][0] == 3       # the live schema was never touched


@postgres
def test_a_restore_sends_one_statement_at_a_time_and_only_the_kinds_it_knows(three, tmp_path):
    """Damage and accidents are caught. (A backup someone forged with care is still theirs to fill: see the module.)"""
    backup.dump(tmp_path / "backup", artifacts=three)
    good = (tmp_path / "backup" / "manifest.json").read_text()

    def a_second_statement(m):
        m["catalog"]["tables"]["tpa_claims"]["columns"][0]["default"] = "''); CREATE TABLE planted (x integer"
    _reseal(tmp_path / "backup", a_second_statement)
    with pytest.raises(BackupError) as e:
        backup.restore(tmp_path / "backup", replace=True)
    assert "multiple commands" in str(e.value) and "Nothing was restored" in str(e.value)

    (tmp_path / "backup" / "manifest.json").write_text(good)

    def not_an_index(m):
        m["catalog"]["tables"]["tpa_claims"]["indexes"].append({"name": "x", "definition": "DROP TABLE tpa_events"})
    _reseal(tmp_path / "backup", not_an_index)
    with pytest.raises(BackupError) as e:
        backup.restore(tmp_path / "backup", replace=True)
    assert "is not described as CREATE INDEX" in str(e.value)

    assert _sql("SELECT count(*) FROM tpa_claims", tenant="alpha")[0][0] == 3       # both times the schema stayed as it was
    assert _sql("SELECT count(*) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = %s AND c.relname = 'planted'",
                (db.db_schema(),))[0][0] == 0
    (tmp_path / "backup" / "manifest.json").write_text(good)
    backup.restore(tmp_path / "backup", replace=True)                    # the untouched backup still restores


@postgres
def test_a_restore_gives_up_when_the_tables_are_in_use(three, tmp_path, monkeypatch):
    import psycopg
    backup.dump(tmp_path / "backup", artifacts=three)
    monkeypatch.setattr(backup, "LOCK_WAIT", "300ms")
    with psycopg.connect(APP) as busy:                                   # a request of the application, in the middle of its transaction
        busy.execute(f'SELECT count(*) FROM "{db.db_schema()}".tpa_claims')
        with pytest.raises(BackupError) as e:
            backup.restore(tmp_path / "backup", replace=True)
        assert "stop the application first" in str(e.value) and "Nothing was restored" in str(e.value)
    assert _sql("SELECT count(*) FROM tpa_claims", tenant="alpha")[0][0] == 3


@postgres
def test_what_it_cannot_write_out_again_stops_the_backup(three, tmp_path):
    for make, undo, found in (
            ("CREATE VIEW open_claims AS SELECT id FROM tpa_claims", "DROP VIEW open_claims", "views: open_claims"),
            ("CREATE TYPE mood AS ENUM ('ok')", "DROP TYPE mood", "types: _mood, mood"),
            ("CREATE FUNCTION one() RETURNS integer LANGUAGE sql AS 'SELECT 1'", "DROP FUNCTION one()", "functions: one"),
            ("CREATE TABLE by_month (id integer) PARTITION BY RANGE (id)", "DROP TABLE by_month", "partitioned or foreign tables: by_month"),
            ("CREATE TABLE fresh (id integer GENERATED ALWAYS AS IDENTITY)", "DROP TABLE fresh", "identity or generated columns: fresh.id"),
            ("COMMENT ON CONSTRAINT tpa_claims_pkey ON tpa_claims IS 'x'", "COMMENT ON CONSTRAINT tpa_claims_pkey ON tpa_claims IS NULL",
             "comments on indexes, sequences or constraints: tpa_claims_pkey")):
        _sql(make)
        with pytest.raises(BackupError) as e:
            backup.dump(tmp_path / "backup", artifacts=three)
        assert found in str(e.value) and "pg_dump" in str(e.value) and not (tmp_path / "backup").exists(), make
        _sql(undo)
    _sql("CREATE TABLE notes (id text, tenant_id text)")
    _sql("ALTER TABLE notes ENABLE ROW LEVEL SECURITY")
    _sql("ALTER TABLE notes FORCE ROW LEVEL SECURITY")
    _sql("CREATE POLICY own ON notes USING (id = current_user)")       # row-level security, but not by tenant
    with pytest.raises(BackupError) as e:
        backup.dump(tmp_path / "backup", artifacts=three)
    assert "notes" in str(e.value) and "not the tenant policy" in str(e.value) and not list((tmp_path / "backup").rglob("*"))
    _sql("DROP TABLE notes")
    assert backup.dump(tmp_path / "backup", artifacts=three)["not_checked"] == []       # with all of that gone it runs again


@postgres
def test_a_table_it_could_not_count_is_never_called_checked(three, tmp_path, monkeypatch):
    counts = backup._counts
    calls = []

    def moving(conn, schema, tables):
        out = counts(conn, schema, tables)
        calls.append(1)
        if len(calls) == 2:                                  # the second count, taken after the rows were read
            out["tpa_events"] = {**out["tpa_events"], "rows": out["tpa_events"]["rows"] + 1}
        return out
    monkeypatch.setattr(backup, "_counts", moving)
    with pytest.raises(BackupError) as e:
        backup.dump(tmp_path / "backup", artifacts=three)
    assert "changed while the backup ran" in str(e.value) and "--allow-unverified" in str(e.value)
    assert not list((tmp_path / "backup").rglob("*"))
    calls.clear()
    m = backup.dump(tmp_path / "backup", artifacts=three, allow_unverified=True)
    assert m["not_checked"] == ["tpa_events"] and m["tables"]["tpa_events"]["checked"].startswith("NOT CHECKED")
    assert m["tables"]["tpa_claims"]["checked"].startswith("the database counts")
    assert backup.restore(tmp_path / "backup", replace=True)["not_checked"] == ["tpa_events"]     # and the restore says so again

    def too_large(conn, schema, tables):
        return {t: {**c, "exact": False} for t, c in counts(conn, schema, tables).items()}
    monkeypatch.setattr(backup, "_counts", too_large)
    with pytest.raises(BackupError) as e:
        backup.dump(tmp_path / "large", artifacts=three)
    assert "could not count this table exactly" in str(e.value)


@unbound
def test_a_table_another_role_owns_cannot_be_counted_and_the_backup_says_so(three, tmp_path):
    """Only a table's owner may have the database count it. Tables made by another role (a migration login, say) are
    read like the rest, but nothing shows that no tenant was missed, so the backup is not kept unless asked for."""
    for sql in ("CREATE TABLE elsewhere (id text NOT NULL, tenant_id text NOT NULL)",
                "ALTER TABLE elsewhere ENABLE ROW LEVEL SECURITY",
                "CREATE POLICY tenant_isolation ON elsewhere USING (tenant_id = current_setting('app.tenant', true))",
                "INSERT INTO elsewhere VALUES ('1', 'alpha'), ('2', 'nobody-listed')",
                "GRANT SELECT ON elsewhere TO PUBLIC"):
        _sql(sql, url=ADMIN)
    with pytest.raises(BackupError) as e:
        backup.dump(tmp_path / "backup", artifacts=three)
    assert "elsewhere: NOT CHECKED" in str(e.value) and "does not own it" in str(e.value) and "1 rows were read" in str(e.value)
    m = backup.dump(tmp_path / "backup", artifacts=three, allow_unverified=True)
    assert m["not_checked"] == ["elsewhere"] and m["tables"]["elsewhere"]["per_tenant"] == {"alpha": 1}      # one row was indeed missed
    assert m["tables"]["tpa_claims"]["checked"].startswith("the database counts")
    assert [g.split(":")[0] for g in m["not_carried"]] == ["elsewhere"]


@postgres
def test_a_table_too_large_for_a_sample_is_counted_by_a_vacuum_that_reads_all_of_it(three, tmp_path):
    """ANALYZE counts a table exactly only while it reads every page of it. With the setting lowered here that is 300
    pages, and the table below has more than twice that. The backup then has the database count it with a VACUUM that
    skips no page, and a tenant nobody named is caught in it all the same."""
    from urllib.parse import quote

    import psycopg

    from codingict.db import DB
    small = APP + ("&" if "?" in APP else "?") + "options=" + quote("-c default_statistics_target=1")
    DB(tmp_path / "big.sqlite", tenant="alpha").store_table("big", "id TEXT NOT NULL, body TEXT", key="id")
    _sql("INSERT INTO big (id, body) SELECT g::text, repeat('x', 400) FROM generate_series(1, 12000) g", tenant="alpha")
    _sql("INSERT INTO big (id, body) VALUES ('1', 'a row of a tenant nobody named')", tenant="ghost")
    with psycopg.connect(small, autocommit=True) as conn:
        counted = backup._counts(conn, db.db_schema(), ["big", "tpa_claims"])
    assert counted["big"]["pages"] > 600 and (counted["big"]["by"], counted["big"]["exact"], counted["big"]["rows"]) == ("VACUUM", True, 12001)
    assert (counted["tpa_claims"]["by"], counted["tpa_claims"]["exact"], counted["tpa_claims"]["rows"]) == ("ANALYZE", True, 5)
    with pytest.raises(BackupError) as e:
        backup.dump(tmp_path / "backup", url=small, artifacts=three)
    assert "big holds 12001 rows but 12000 were read" in str(e.value)
    m = backup.dump(tmp_path / "backup", url=small, artifacts=three, tenants=("ghost",))
    assert m["tables"]["big"]["checked"] == "the database counts 12001 rows in this table, and 12001 were read" and m["not_checked"] == []
    _sql(f'DROP SCHEMA "{db.db_schema()}" CASCADE')
    backup.restore(tmp_path / "backup")
    assert _sql("SELECT count(*), sum(length(body)) FROM big", tenant="alpha") == [(12000, 4800000)]


@postgres
def test_rows_that_belong_to_no_workspace_are_backed_up_too(three, tmp_path):
    """A saved flow thread whose id names no tenant is kept under the tenant "unassigned" (db.secure_checkpoints).
    No folder and no register names that tenant, so the backup always reads it."""
    from codingict.db import UNASSIGNED
    assert backup.UNASSIGNED == UNASSIGNED
    nobody = tmp_path / "another-disk" / "tenants" / UNASSIGNED
    nobody.mkdir(parents=True)
    _claim(nobody, "Patient of no workspace")
    m = backup.dump(tmp_path / "backup", artifacts=three)
    assert m["tenants"] == ["alpha", "beta", "default", "unassigned"] and m["not_checked"] == []
    assert m["tables"]["tpa_claims"]["per_tenant"] == {"alpha": 3, "beta": 1, "default": 1, "unassigned": 1}


@postgres
def test_the_tables_it_makes_are_the_ones_pg_dump_describes(three, tmp_path):
    if not shutil.which("pg_dump"):
        pytest.skip("pg_dump is not installed")

    def described() -> list[str]:
        r = subprocess.run(["pg_dump", "--no-owner", "--no-privileges", "--schema-only", "--schema", db.db_schema(), APP],
                           capture_output=True, text=True)
        if r.returncode != 0 and "server version mismatch" in r.stderr:
            pytest.skip("pg_dump is older than the server")
        assert r.returncode == 0, r.stderr
        return [line for line in r.stdout.splitlines()
                if line.strip() and not line.startswith(("--", "\\restrict", "\\unrestrict"))]
    _ledger()
    before = described()
    assert any("ledger_id_seq" in line and "OWNED BY" in line for line in before) and any("COMMENT ON COLUMN" in line for line in before)
    backup.dump(tmp_path / "backup", artifacts=three)
    backup.restore(tmp_path / "backup", replace=True)
    assert described() == before and len(before) > 50


@postgres
def test_the_backup_can_be_put_back_by_hand_with_psql(three, tmp_path):
    """restore.sql is for a day the module cannot be used. It makes the schema new, and never writes over one."""
    if not shutil.which("psql"):
        pytest.skip("psql is not installed")
    _ledger()
    m = backup.dump(tmp_path / "backup", artifacts=three)

    def by_hand():
        return subprocess.run(["psql", "-q", "-v", "ON_ERROR_STOP=1", "--single-transaction", "-f", "restore.sql", APP],
                              cwd=tmp_path / "backup", capture_output=True, text=True)
    refused = by_hand()
    assert refused.returncode != 0 and "already exists" in refused.stderr
    assert _sql("SELECT count(*) FROM tpa_claims", tenant="alpha")[0][0] == 3
    _sql(f'DROP SCHEMA "{db.db_schema()}" CASCADE')
    done = by_hand()
    assert done.returncode == 0, done.stderr
    second = backup.dump(tmp_path / "second", artifacts=three)          # a backup of what came back is the same backup
    assert second["fingerprint"] == m["fingerprint"] and _lines(tmp_path / "second") == _lines(tmp_path / "backup")
    assert second["sequences"] == m["sequences"] == {"ledger_id_seq": {"last_value": 3, "is_called": True}}
    assert _sql("SELECT count(*) FROM tpa_claims")[0][0] == 0           # row-level security is on again here too


@postgres
def test_a_backup_restores_into_a_schema_of_another_name(three, tmp_path, monkeypatch):
    m = backup.dump(tmp_path / "backup", artifacts=three)
    first, other = db.db_schema(), db.db_schema() + "_b"
    out = backup.restore(tmp_path / "backup", schema=other)
    assert out["schema"] == other and _sql("SELECT count(*) FROM tpa_claims", tenant="alpha")[0][0] == 3     # the first is as it was
    monkeypatch.setenv("CODINGICT_DB_SCHEMA", other)
    with pytest.raises(BackupError) as e:
        backup.restore(tmp_path / "backup", replace=True)                # this environment names another schema than the backup's
    assert "--schema" in str(e.value) and first in str(e.value)
    copy = backup.dump(tmp_path / "copy", artifacts=three)
    assert copy["schema"] == other and copy["fingerprint"] == m["fingerprint"] and _lines(tmp_path / "copy") == _lines(tmp_path / "backup")
    assert len(Claims(three / "tenants" / "alpha" / "tpa.sqlite").list()) == 3      # and the application reads it there


@postgres
def test_a_schema_is_described_in_the_same_words_by_every_server_version():
    """The hosted database runs PostgreSQL 18 and this suite also runs on 16. A backup taken on one restores on the
    other only if both describe a schema identically, so the description of one small schema is pinned here. It
    covers what the application's tables use: a serial id, defaults, a primary key, a unique and a check constraint,
    a foreign key, a partial index on an expression, comments, and the tenant policy with forced row-level security.
    PostgreSQL 18 lists every NOT NULL as a constraint of its own; the description leaves those to the columns."""
    _sql(f'CREATE SCHEMA "{db.db_schema()}"')
    for sql in (
            "CREATE TABLE plain (id bigserial PRIMARY KEY, note text NOT NULL DEFAULT 'none', at double precision, tags text[], body jsonb, "
            "UNIQUE (note, at), CHECK (at IS NULL OR at >= 0))",
            "CREATE INDEX plain_note ON plain (lower(note)) WHERE at IS NOT NULL",
            "COMMENT ON TABLE plain IS 'kept by hand'",
            "COMMENT ON COLUMN plain.note IS 'free text'",
            "CREATE TABLE owned (tenant_id text NOT NULL DEFAULT current_setting('app.tenant', true), id text NOT NULL, "
            "plain_id bigint REFERENCES plain (id), amount numeric(12, 2), PRIMARY KEY (tenant_id, id))",
            "ALTER TABLE owned ENABLE ROW LEVEL SECURITY",
            "ALTER TABLE owned FORCE ROW LEVEL SECURITY",
            "CREATE POLICY tenant_isolation ON owned USING (tenant_id = current_setting('app.tenant', true)) "
            "WITH CHECK (tenant_id = current_setting('app.tenant', true))",
            "COMMENT ON POLICY tenant_isolation ON owned IS 'tenant policy'"):
        _sql(sql)
    import psycopg
    with psycopg.connect(APP, autocommit=True) as conn:
        conn.execute(f'SET search_path TO "{db.db_schema()}"')
        described = backup.shape(backup.catalog(conn, db.db_schema()))
        assert backup.unsupported(conn, db.db_schema()) == []
    kinds = {k["kind"] for t in described["tables"].values() for k in t["constraints"]}
    assert kinds == {"p", "u", "c", "f"}, kinds
    assert [c["name"] for c in described["tables"]["owned"]["columns"] if c["not_null"]] == ["tenant_id", "id"]
    # If this fails on a new server version, the message is that version's description: compare it with the old one.
    assert backup.fingerprint(described) == "51234f67490dddf67986fc36fab43e173d60bcfb5fc1c5006cf875d6230f1a2a", \
        json.dumps(described, sort_keys=True)


# The tables of the hosted database, as a backup taken there listed them on 19 Dec 2026.
HOSTED = {"billing_outbox", "canonical_cases", "case_events", "case_links", "checkpoint_blobs", "checkpoint_migrations",
          "checkpoint_writes", "checkpoints", "encounters", "events", "extraction_events", "extractions", "inbound_messages",
          "intake_cases", "integration_keys", "qa_items", "store_adoptions", "tpa_claims", "tpa_events", "tpa_outbox",
          "us_claims", "us_events", "us_files", "us_inbound", "us_outbox", "us_seq", "users"}


@postgres
def test_the_whole_showcase_comes_back(tmp_path, monkeypatch):
    """Every table the hosted database holds, filled the way the application fills it: the showcase (coded notes, one
    waiting for a coder and one with a query sent; the bill and its estimate; the case registry; a US claim paid and
    one denied; an Indian cashless claim up to its payment instruction), then a sign-in, a QA sample, an intake case,
    a document reading, a sending system's key with a message, and a claim waiting for the billing system. The
    database is lost and restored: it is the same row for row, and a restarted application finds its notes and
    claims in the states they were in and can go on working them."""
    from codingict import demo, integrations, llm as llm_mod
    from codingict.graph import Workspace
    from codingict.ingest.assemble import Cases, identity
    from codingict.ingest.extractions import ExtractionStore
    from codingict.qa import QA
    from codingict.rcm.claims import UsClaims
    from codingict.users import UserStore
    monkeypatch.setattr(llm_mod, "review_codes", lambda *a, **k: {
        "agree": True, "missing_codes": [], "unsupported_codes": [], "em_agree": True, "suggested_em": None,
        "confidence": 1.0, "rationale": "test second opinion agrees", "provider": "test", "model": "test"})
    shutil.copytree(ROOT / "artifacts/models/synthetic-v1", tmp_path / "models/synthetic-v1")
    ws = Workspace(tmp_path, default_model="synthetic-v1")
    shown = demo.seed(ws)
    assert shown["all_as_expected"], shown
    notes = {c["key"]: (c["encounter_id"], ws.view(c["encounter_id"])["status"]) for c in shown["cases"]}
    claims = {c["key"]: (c["claim_id"], c["state"]) for c in shown["claims"]}
    assert {"pending_review", "finalized", "query_sent"} <= {status for _, status in notes.values()}
    assert claims["us-paid"][1] == "paid" and claims["india-cashless"][1] == "payment_instructed"
    UserStore(tmp_path / "users.sqlite").login("coder@demo.example", "Coder", "google")
    assert QA(tmp_path).draw(ws, pct=100, minimum=1, seed=1)["drawn"] >= 1
    Cases(tmp_path / "cases.sqlite").attach({"sha256": "a" * 64, "filename": "note.txt", "type": "clinical_note"},
                                           identity("SYNTHETIC\nPatient Name: Asha Verma\nUHID: DH-204511\nDate of Admission: 11/11/2026"))
    ExtractionStore(tmp_path / "extractions.sqlite", "default").record(
        {"file": {"sha256": "a" * 64}, "text": "SYNTHETIC", "class": {}, "record": {"total": 100}, "layout": {"engine": "basic"},
         "route": "auto", "reasons": []}, "note.txt", "coder@demo.example")
    keys = Integrations(tmp_path)
    keys.begin(keys.check(*integrations.parse(keys.create("Demo HIS (fictional)", "admin@demo.example")["key"])[1:]), b"MSH|synthetic")
    Outbox(tmp_path / "outbox.sqlite").enqueue({"encounter_id": "enc-1", "icd10": [{"code": "I10"}]}, "https://claims.example/hook", "human")

    m = backup.dump(tmp_path / "backup", artifacts=tmp_path)
    assert m["not_checked"] == [] and m["not_carried"] == []
    assert set(m["tables"]) == HOSTED, sorted(set(m["tables"]) ^ HOSTED)
    whole = {name for name, t in m["tables"].items() if not t["bound"]}  # read whole: row-level security does not cover them
    assert whole == {"checkpoint_migrations", "users"}, sorted(whole)   # shared on purpose; every other table is tenant by tenant
    assert all(t["rows"] > 0 for t in m["tables"].values()), [n for n, t in m["tables"].items() if not t["rows"]]
    before = _everything(ADMIN) if ADMIN else None
    db.close_pools()
    _sql(f'DROP SCHEMA "{db.db_schema()}" CASCADE')
    out = backup.restore(tmp_path / "backup")
    assert out["rows"] == sum(t["rows"] for t in m["tables"].values()) > 100
    if before is not None:
        assert _everything(ADMIN) == before

    again = Workspace(tmp_path, default_model="synthetic-v1")           # a restarted application
    assert {k: (e, again.view(e)["status"]) for k, (e, _) in notes.items()} == notes
    us, india = UsClaims(tmp_path / "us_claims.sqlite"), Claims(tmp_path / "tpa.sqlite")
    assert us.get(claims["us-paid"][0])["state"] == "paid" and us.get(claims["us-denied"][0])["state"] == "denied"
    assert india.get(claims["india-cashless"][0])["state"] == "payment_instructed"
    waiting = next(e for e, status in notes.values() if status == "pending_review")
    assert again.review(waiting, "approve", reviewer="lead@x.test")["status"] == "finalized"     # its saved state came back whole
    assert backup.dump(tmp_path / "second", artifacts=tmp_path)["fingerprint"] == m["fingerprint"]


@postgres
def test_the_application_carries_on_after_a_restore(tmp_path, monkeypatch):
    """Notes coded through the API, one of them paused for a coder; then the database is lost and restored. The
    paused note is still there to be approved, which needs its saved state (bytes and JSON) to be exactly as it was."""
    from fastapi.testclient import TestClient

    from codingict import api, integrations as keys
    for name in ("MULTI_TENANT", "BACKEND_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    shutil.copytree(MODELS, tmp_path / "models")
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path)
    monkeypatch.setattr(api, "BACKEND_TOKEN", "")
    api.ws.cache_clear(); api.users.cache_clear(); keys.store_for.cache_clear()
    try:
        c, who = TestClient(api.app), {"x-user-email": "coder@x.test"}
        samples = c.get("/samples").json()
        made = [c.post("/encounters", json={"text": s["text"]}, headers=who).json() for s in samples[:4]]
        waiting = [e["encounter_id"] for e in made if e["status"] == "pending_review"]
        assert waiting, [e["status"] for e in made]
        listed = sorted(e["encounter_id"] for e in c.get("/encounters?limit=50").json()["items"])
        audit = c.get(f"/encounters/{waiting[0]}/audit").json()

        m = backup.dump(tmp_path / "backup", artifacts=tmp_path)
        assert m["not_checked"] == [] and m["tables"]["encounters"]["rows"] == 4 and m["tables"]["checkpoints"]["rows"] > 0
        _sql(f'DROP SCHEMA "{db.db_schema()}" CASCADE')
        backup.restore(tmp_path / "backup")
        api.ws.cache_clear(); api.users.cache_clear(); keys.store_for.cache_clear()      # as a restarted application

        c = TestClient(api.app)
        assert sorted(e["encounter_id"] for e in c.get("/encounters?limit=50").json()["items"]) == listed
        assert c.get(f"/encounters/{waiting[0]}/audit").json() == audit
        done = c.post(f"/encounters/{waiting[0]}/review", json={"action": "approve"}, headers={"x-user-email": "lead@x.test"})
        assert done.status_code == 200 and done.json()["status"] == "finalized"
        assert c.post("/encounters", json={"text": samples[4]["text"]}, headers=who).status_code == 200      # and new work goes on
    finally:
        api.ws.cache_clear(); api.users.cache_clear(); keys.store_for.cache_clear()


@postgres
def test_the_command_line_dumps_checks_and_restores(three, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("CODINGICT_ARTIFACTS", str(three))
    _sql("GRANT SELECT ON tpa_claims TO PUBLIC")                         # something a backup does not carry
    assert backup.main(["dump", "--out", str(tmp_path / "backup")]) == 0
    said = capsys.readouterr().out
    assert "tenants: alpha, beta, default" in said and "every tenant table was checked" in said
    assert "1 grant(s) are not in the backup" in said and "tpa_claims: " in said
    assert backup.main(["check", "--in", str(tmp_path / "backup")]) == 0 and "1 grant(s) are not in the backup" in capsys.readouterr().out
    assert backup.main(["restore", "--in", str(tmp_path / "backup")]) == 2 and "--replace" in capsys.readouterr().err
    assert backup.main(["restore", "--in", str(tmp_path / "backup"), "--replace"]) == 0
    said = capsys.readouterr().out
    assert "restored" in said and "give them again after a restore" in said
    assert _sql("SELECT count(*) FROM tpa_claims", tenant="alpha")[0][0] == 3
    assert _sql("SELECT c.relacl IS NULL FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = %s AND c.relname = 'tpa_claims'",
                (db.db_schema(),))[0][0] is True                         # the grant did not come back by itself


# ------------------------------------------------------------------------------------------------ the scripts
def _script(name: str, *args, **env) -> subprocess.CompletedProcess:
    full = {**os.environ, "PYTHON": sys.executable, "ASSURANCE_ADMIN_URL": "", **env}
    return subprocess.run(["bash", str(SCRIPTS / name), *map(str, args)], env=full, capture_output=True, text=True, timeout=300)


@postgres
@pytest.mark.parametrize("encrypted", [False, True])
def test_the_backup_script_exports_with_the_applications_login_and_restores(three, tmp_path, encrypted):
    save, back = {"ARTIFACTS": str(three)}, {"ARTIFACTS": str(tmp_path / "artifacts-back")}
    if encrypted:
        if not (shutil.which("age") and shutil.which("age-keygen")):
            pytest.skip("needs age")
        subprocess.run(["age-keygen", "-o", str(tmp_path / "key.txt")], check=True, capture_output=True)
        public = subprocess.run(["age-keygen", "-y", str(tmp_path / "key.txt")], check=True, capture_output=True, text=True).stdout.strip()
        save.update(BACKUP_AGE_RECIPIENT=public, BACKUP_ENCRYPT="required")
        back.update(BACKUP_AGE_IDENTITY=str(tmp_path / "key.txt"))
    out = tmp_path / "saved"
    done = _script("state_backup.sh", out, **save)
    assert done.returncode == 0, done.stderr
    end = ".age" if encrypted else ""
    assert sorted(p.name for p in out.iterdir()) == sorted(["SHA256SUMS", "artifacts.tgz" + end, "database.tgz" + end])
    assert {stat.S_IMODE(p.stat().st_mode) for p in out.iterdir()} == {0o600}
    assert (out / ("database.tgz" + end)).read_bytes().startswith(b"age-encryption.org/v1" if encrypted else b"\x1f\x8b")

    refused = _script("state_restore.sh", out, **back)                  # the database step needs CONFIRM=yes
    assert refused.returncode != 0 and "CONFIRM=yes" in refused.stderr
    assert _sql("SELECT count(*) FROM tpa_claims", tenant="alpha")[0][0] == 3
    _sql(f'DROP SCHEMA "{db.db_schema()}" CASCADE')
    if encrypted:
        no_key = _script("state_restore.sh", out, CONFIRM="yes", ARTIFACTS=str(tmp_path / "nothing"))
        assert no_key.returncode != 0 and "BACKUP_AGE_IDENTITY" in no_key.stderr and not (tmp_path / "nothing").exists()
    done = _script("state_restore.sh", out, CONFIRM="yes", **back)
    assert done.returncode == 0, done.stderr
    assert "Database restored." in done.stdout and (tmp_path / "artifacts-back" / "tenants" / "alpha").is_dir()
    assert _sql("SELECT count(*) FROM tpa_claims", tenant="alpha")[0][0] == 3 and _sql("SELECT count(*) FROM tpa_claims")[0][0] == 0
    assert len(_lines(_backed_up(tmp_path / "after", three))["tpa_claims"]) == 5
    assert len(Claims(three / "tenants" / "beta" / "tpa.sqlite").list()) == 1


@postgres
def test_the_backup_script_saves_nothing_when_the_export_fails(three, tmp_path):
    elsewhere = tmp_path / "another-disk" / "tenants" / "ghost"
    elsewhere.mkdir(parents=True)
    _claim(elsewhere, "Patient ghost")
    out = tmp_path / "saved"
    failed = _script("state_backup.sh", out, ARTIFACTS=str(three))
    assert failed.returncode != 0 and "rows were left out" in failed.stderr and "Backup FAILED: nothing was saved" in failed.stderr
    assert list(out.iterdir()) == []
    named = _script("state_backup.sh", out, ARTIFACTS=str(three), BACKUP_TENANTS="ghost")
    assert named.returncode == 0, named.stderr
    assert (out / "database.tgz").is_file() and not list(out.glob("*.partial"))

    # Where Python cannot be used, the script falls back to pg_dump, which refuses this login: again nothing is saved.
    other = tmp_path / "saved-2"
    failed = _script("state_backup.sh", other, ARTIFACTS=str(three), PYTHON=str(tmp_path / "no-python"))
    assert failed.returncode != 0 and "note: could not ask the database" in failed.stderr and list(other.iterdir()) == []


@unbound
def test_the_backup_script_keeps_pg_dump_for_a_login_that_is_not_bound(three, tmp_path):
    if not shutil.which("pg_dump"):
        pytest.skip("pg_dump is not installed")
    out = tmp_path / "saved"
    done = _script("state_backup.sh", out, ARTIFACTS=str(three), DATABASE_URL=ADMIN)
    if done.returncode != 0 and "server version mismatch" in done.stderr:
        pytest.skip("pg_dump is older than the server")
    assert done.returncode == 0, done.stderr
    assert (out / "database.dump").is_file() and not (out / "database.tgz").exists() and "note:" not in done.stderr
