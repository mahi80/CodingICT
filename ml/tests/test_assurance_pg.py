"""M12: the assurance log and controls in PostgreSQL, where the application's database role can read them and
nothing more. Needs a PostgreSQL with an owner login (DATABASE_ADMIN_URL) beside the application's (DATABASE_URL);
the CI job `ml-postgres` has both. The command-line tests at the end run everywhere."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import uuid
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlparse

import pytest

from codingict import db, ops_alerts
from codingict.assurance import (
    AssuranceStore,
    Controls,
    TamperedError,
    forced_review,
    pg,
    run_once,
)
from codingict.assurance.report import report

ADMIN, APP = os.environ.get("DATABASE_ADMIN_URL"), os.environ.get("DATABASE_URL")
NOTE = "ASSESSMENT: essential hypertension, stable. Denies chest pain."
GOOD = [{"code": "I10", "evidence": [{"start": 12, "end": 34, "text": "essential hypertension"}]}]
NEGATED = [{"code": "R07.9", "evidence": [{"start": 44, "end": 61, "text": "Denies chest pain"}]}]


class FakeWS:
    def __init__(self, root, cases):
        self.root, self.tenant, self.cases = root, "t", cases

    def encounters(self, status=None, queue=None, limit=200):
        return [{"encounter_id": k, "status": "finalized", "decision": "auto"} for k in self.cases]

    def view(self, eid):
        text, codes = self.cases[eid]
        return {"encounter_id": eid, "status": "finalized", "text": text, "result": {"codes": codes, "llm": {"agree": True}},
                "claim": {"source": "autonomous", "icd10": [{"code": c["code"]} for c in codes], "em": None}}

    def audit(self, eid):
        return [{"event_type": "EncounterReceived", "payload": {"date_of_service": "2026-12-01"}}]


def _entry(eid: str) -> dict:
    """A re-verification record as the worker writes it."""
    return {"encounter_id": eid, "date_of_service": "2026-12-01", "market": "US", "codes": ["I10"], "findings": [],
            "hard": 0, "llm_disagreed": False}


def _admin(sql: str, params: tuple = ()):
    import psycopg
    with psycopg.connect(ADMIN, autocommit=True) as c:
        cur = c.execute(sql, params)
        return cur.fetchall() if cur.description else []


def _as(url: str, sql: str, params: tuple = (), tenant: str | None = None):
    import psycopg
    with psycopg.connect(url, autocommit=True) as c:
        if tenant is not None:
            c.execute("SELECT set_config('app.tenant', %s, false)", (tenant,))
        cur = c.execute(sql, params)
        return cur.fetchall() if cur.description else []


@pytest.fixture
def roles(monkeypatch):
    """A writer role made for this test, the assurance schema set up by the owner, and ASSURANCE_DATABASE_URL set."""
    if not (ADMIN and APP):
        pytest.skip("needs PostgreSQL with DATABASE_URL and DATABASE_ADMIN_URL")
    name, password = f"aw_{uuid.uuid4().hex[:10]}", uuid.uuid4().hex
    _admin(f"CREATE ROLE {name} LOGIN PASSWORD '{password}' NOSUPERUSER NOCREATEDB NOCREATEROLE")
    u = urlparse(APP)
    writer_url = u._replace(netloc=f"{name}:{password}@{u.hostname}:{u.port or 5432}").geturl()
    monkeypatch.setenv("ASSURANCE_DATABASE_URL", writer_url)
    schema, reader = pg.schema(), pg.role_of(APP)          # conftest gives every test its own CODINGICT_DB_SCHEMA
    pg.apply_setup(ADMIN, schema, name, reader)
    pg._adopted.clear()
    pg._cache.clear()
    yield SimpleNamespace(writer=name, reader=reader, schema=schema, writer_url=writer_url,
                          log=f'"{schema}".log', controls=f'"{schema}".controls')
    db.close_pools()                                         # the writer's connections, before its role is dropped
    _admin(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
    _admin(f"DROP OWNED BY {name}")
    _admin(f"DROP ROLE {name}")


def test_the_server_confirms_the_separation_and_setup_can_run_again(roles, tmp_path):
    sep = pg.separation(fresh=True)
    assert sep == {"mode": "postgres", "schema": roles.schema, "reader": roles.reader, "writer": roles.writer,
                   "owner": pg.role_of(ADMIN), "separated": True, "problems": []}
    AssuranceStore(tmp_path).append("reverified", _entry("e1"))
    assert pg.apply_setup(ADMIN, roles.schema, roles.writer, roles.reader) > 10       # again: nothing lost, still tight
    assert pg.separation(fresh=True)["separated"] is True
    assert AssuranceStore(tmp_path).verify()["entries"] == 1


def test_setup_can_run_again_while_the_log_is_being_read_and_written(roles):
    """Run statement by statement, each policy is gone for an instant between its DROP and its CREATE: the reader sees
    an empty log and the writer is refused. Setup is one transaction, so an operator can run it again on a live system."""
    import psycopg
    add = f"INSERT INTO {roles.log} (tenant_id, at, kind, prev, hash, entry) VALUES ('alpha', %s, 'k', %s, %s, '{{}}')"
    for i in range(5):
        _as(roles.writer_url, add, (float(i), f"p{i}", f"h{i}"))
    stop, counts, refused = threading.Event(), set(), []

    def read():
        with psycopg.connect(APP, autocommit=True) as r:
            r.execute("SELECT set_config('app.tenant', 'alpha', false)")
            while not stop.is_set():
                counts.add(r.execute(f"SELECT COUNT(*) FROM {roles.log} WHERE at < 5").fetchone()[0])

    def write():
        with psycopg.connect(roles.writer_url, autocommit=True) as w:
            k = 100
            while not stop.is_set():
                k += 1
                try:
                    w.execute(add, (float(k), f"p{k}", f"h{k}"))
                except Exception as e:  # noqa: BLE001  the test counts them
                    refused.append(str(e).split("\n")[0])
    threads = [threading.Thread(target=read), threading.Thread(target=write)]
    for t in threads:
        t.start()
    try:
        for _ in range(25):
            pg.apply_setup(ADMIN, roles.schema, roles.writer, roles.reader)
    finally:
        stop.set()
        for t in threads:
            t.join(30)
    assert refused == [] and counts == {5}


def test_the_application_role_can_read_its_own_tenant_and_cannot_write(roles, tmp_path):
    import psycopg
    AssuranceStore(tmp_path).append("reverified", _entry("e1"))
    Controls(tmp_path).demote("R07", "seeded", {})
    assert len(_as(APP, f"SELECT entry FROM {roles.log}", tenant="default")) == 1
    assert _as(APP, f"SELECT entry FROM {roles.log}") == []                          # no tenant set: no rows
    assert _as(APP, f"SELECT entry FROM {roles.log}", tenant="someone-else") == []
    assert _as(APP, f"SELECT body FROM {roles.controls}", tenant="someone-else") == []
    row = ("default", 1.0, "reverified", "x", "y", "{}")
    for sql, params in [
        (f"INSERT INTO {roles.log} (tenant_id, at, kind, prev, hash, entry) VALUES (%s,%s,%s,%s,%s,%s)", row),
        (f"UPDATE {roles.log} SET entry = '{{}}'", ()), (f"DELETE FROM {roles.log}", ()), (f"TRUNCATE {roles.log}", ()),
        (f"INSERT INTO {roles.controls} (tenant_id, body, updated) VALUES ('default', '{{}}', 1)", ()),
        (f"UPDATE {roles.controls} SET body = '{{\"families\": {{}}, \"all\": null}}'", ()),
        (f"DELETE FROM {roles.controls}", ()), (f'CREATE TABLE "{roles.schema}".mine (x int)', ()),
        (f"ALTER TABLE {roles.log} DISABLE TRIGGER log_no_change", ()), (f"SET ROLE {roles.writer}", ()),
    ]:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            _as(APP, sql, params, tenant="default")
    # The same through the connection the coding path uses.
    conn = db.DB(tmp_path / "unused.sqlite", url=APP)
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        conn.execute(f"DELETE FROM {roles.controls}")
    assert "R07" in forced_review(tmp_path, ["R07.9"])                               # the pause is still there


def test_nobody_can_change_or_delete_a_log_entry(roles, tmp_path):
    import psycopg
    s = AssuranceStore(tmp_path)
    s.append("reverified", _entry("e1"))
    for sql in (f"UPDATE {roles.log} SET kind = 'x'", f"DELETE FROM {roles.log}", f"TRUNCATE {roles.log}",
                f"ALTER TABLE {roles.log} DISABLE TRIGGER log_no_change", f"DROP TABLE {roles.log}"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            _as(roles.writer_url, sql)                                               # the writer may only add
    for sql in (f"UPDATE {roles.log} SET kind = 'x'", f"DELETE FROM {roles.log}", f"TRUNCATE {roles.log}"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege, match="append-only"):
            _admin(sql)                                                              # even the owner hits the trigger
    assert s.verify()["entries"] == 1


def test_an_entry_changed_behind_the_trigger_breaks_the_chain_and_raises_the_alarm(roles, tmp_path):
    s = AssuranceStore(tmp_path)
    for i in range(3):
        s.append("reverified", _entry(f"e{i}"))
    _admin(f"ALTER TABLE {roles.log} DISABLE TRIGGER log_no_change")
    assert any("triggers" in p for p in pg.separation(fresh=True)["problems"])
    sent = []
    assert ops_alerts.check_integrity(tmp_path, post=lambda *a, **k: sent.append(a), mailer=lambda *a, **k: None) == []
    assert ops_alerts.state(tmp_path)["assurance.separation"]["open"] is True       # a disabled trigger is an alert
    entry = json.loads(_admin(f"SELECT entry FROM {roles.log} ORDER BY seq LIMIT 1 OFFSET 1")[0][0])
    entry["codes"] = ["Z00.00"]
    _admin(f"UPDATE {roles.log} SET entry = %s WHERE hash = %s", (json.dumps(entry, sort_keys=True), entry["hash"]))
    _admin(f"ALTER TABLE {roles.log} ENABLE TRIGGER log_no_change")
    assert pg.separation(fresh=True)["separated"] is True                            # the roles are fine again...
    with pytest.raises(TamperedError, match="entry 2"):
        s.verify()                                                                   # ...and the edit still shows
    assert ops_alerts.check_integrity(tmp_path, post=lambda *a, **k: None, mailer=lambda *a, **k: None) == ["assurance/log.jsonl"]
    assert ops_alerts.state(tmp_path)["integrity.assurance"]["open"] is True


def test_the_worker_demotes_through_the_writer_and_the_coding_path_obeys(roles, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from codingict import api
    ws = FakeWS(tmp_path, {"e1": (NOTE, GOOD), "e2": (NOTE, NEGATED)})
    out = run_once(ws, "US")
    assert out["with_hard_findings"] == 1 and out["demoted"] == ["R07"] and out["chain"] == 3
    assert not (tmp_path / "assurance" / "log.jsonl").exists() and not (tmp_path / "assurance" / "controls.json").exists()
    assert "R07" in forced_review(tmp_path, ["R07.9", "I10"]) and forced_review(tmp_path, ["I10"]) is None
    rep = report(tmp_path)
    assert rep["reverified"] == 2 and rep["chain"]["entries"] == 3 and rep["store"]["separated"] is True
    assert rep["controls"]["families"]["R07"]["reason"]
    assert run_once(ws, "US")["reverified"] == 0                                     # already checked: read back from PG

    monkeypatch.setattr(api, "ws", lambda: SimpleNamespace(root=tmp_path))
    c = TestClient(api.app)
    assert c.get("/assurance").json()["store"]["mode"] == "postgres"
    r = c.post("/assurance/restore", json={"family": "R07", "reason": "rule fixed and re-audited"})
    assert r.status_code == 200 and forced_review(tmp_path, ["R07.9"]) is None
    assert [e["kind"] for e in AssuranceStore(tmp_path).entries()] == ["reverified", "reverified", "demoted", "restored"]
    assert ops_alerts.check_integrity(tmp_path, post=lambda *a, **k: None, mailer=lambda *a, **k: None) == []
    assert "assurance.separation" not in ops_alerts.state(tmp_path)


def test_a_file_log_is_carried_over_once_with_every_hash(roles, tmp_path, monkeypatch):
    writer_url = os.environ["ASSURANCE_DATABASE_URL"]
    monkeypatch.delenv("ASSURANCE_DATABASE_URL")                                     # the workspace starts as files
    f = AssuranceStore(tmp_path)
    for i in range(3):
        f.append("reverified", _entry(f"e{i}"))
    Controls(tmp_path).demote("R07", "found while on files", {})
    before = f.entries()

    monkeypatch.setenv("ASSURANCE_DATABASE_URL", writer_url)                         # the owner switches it on
    s = AssuranceStore(tmp_path)
    assert s.entries() == before and "R07" in forced_review(tmp_path, ["R07.9"])     # nothing is lost in between
    assert _admin(f"SELECT count(*) FROM {roles.log}")[0][0] == 0
    assert s.adopt() == 3 and s.adopt() == 0
    after = s.entries()
    assert after[:3] == before and after[3]["kind"] == "adopted_file_log" and after[3]["head"] == before[-1]["hash"]
    assert s.verify()["entries"] == 4 and s.checked() == {"e0", "e1", "e2"}
    assert json.loads(_admin(f"SELECT body FROM {roles.controls}")[0][0])["families"]["R07"]["reason"] == "found while on files"
    Controls(tmp_path).restore("R07")
    assert forced_review(tmp_path, ["R07.9"]) is None                                # PostgreSQL now decides, not the file
    assert "R07" in json.loads((tmp_path / "assurance" / "controls.json").read_text())["families"]


def test_a_broken_file_log_is_not_carried_over(roles, tmp_path, monkeypatch):
    writer_url = os.environ["ASSURANCE_DATABASE_URL"]
    monkeypatch.delenv("ASSURANCE_DATABASE_URL")
    f = AssuranceStore(tmp_path)
    for i in range(3):
        f.append("reverified", _entry(f"e{i}"))
    lines = f.path.read_text().splitlines()
    lines[1] = lines[1].replace("I10", "Z00.00")
    f.path.write_text("\n".join(lines) + "\n")
    monkeypatch.setenv("ASSURANCE_DATABASE_URL", writer_url)
    with pytest.raises(TamperedError, match="not carried over"):
        AssuranceStore(tmp_path).adopt()
    assert _admin(f"SELECT count(*) FROM {roles.log}")[0][0] == 0


def test_each_tenant_has_its_own_chain(roles, tmp_path):
    a, b = tmp_path / "tenants" / "alpha", tmp_path / "tenants" / "beta"
    for root, n in ((a, 2), (b, 3)):
        for i in range(n):
            AssuranceStore(root).append("reverified", _entry(f"e{i}"))
    Controls(a).demote("R07", "alpha only", {})
    assert AssuranceStore(a).verify()["entries"] == 2 and AssuranceStore(b).verify()["entries"] == 3
    assert AssuranceStore(a).verify()["head"] != AssuranceStore(b).verify()["head"]
    assert "R07" in forced_review(a, ["R07.9"]) and forced_review(b, ["R07.9"]) is None
    assert len(_as(APP, f"SELECT 1 FROM {roles.log}", tenant="alpha")) == 2
    assert pg.tenant_key(tmp_path) == "default" and pg.tenant_key(a) == "alpha"


def test_appends_at_the_same_moment_keep_one_chain(roles, tmp_path):
    errors = []

    def work(k):
        try:
            for i in range(5):
                AssuranceStore(tmp_path).append("reverified", _entry(f"e{k}-{i}"))
        except Exception as e:  # noqa: BLE001
            errors.append(e)
    threads = [threading.Thread(target=work, args=(k,)) for k in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == [] and AssuranceStore(tmp_path).verify()["entries"] == 30
    assert len(AssuranceStore(tmp_path).checked()) == 30


def test_a_store_that_cannot_be_read_stops_auto_coding(roles, tmp_path, monkeypatch):
    monkeypatch.setenv("CODINGICT_DB_SCHEMA", f"t_{uuid.uuid4().hex[:12]}")          # a schema nobody set up
    assert "failing closed" in forced_review(tmp_path, ["I10"])
    sep = pg.separation(fresh=True)
    assert sep["separated"] is False and any("not set up" in p for p in sep["problems"])
    ops_alerts.check_integrity(tmp_path, post=lambda *a, **k: None, mailer=lambda *a, **k: None)
    assert ops_alerts.state(tmp_path)["assurance.separation"]["severity"] == "critical"


def test_the_check_names_what_is_wrong(roles, tmp_path, monkeypatch):
    _admin(f"GRANT INSERT ON {roles.log} TO {roles.reader}")
    assert f"the application role ({roles.reader}) has INSERT on the assurance log" in pg.separation(fresh=True)["problems"]
    _admin(f"REVOKE INSERT ON {roles.log} FROM {roles.reader}")
    _admin(f"GRANT {roles.writer} TO {roles.reader}")
    assert any("member of the writer role" in p for p in pg.separation(fresh=True)["problems"])
    _admin(f"REVOKE {roles.writer} FROM {roles.reader}")
    _admin(f"GRANT DELETE ON {roles.log} TO {roles.writer}")
    assert any("writer role" in p and "DELETE" in p for p in pg.separation(fresh=True)["problems"])
    _admin(f"REVOKE DELETE ON {roles.log} FROM {roles.writer}")
    assert pg.separation(fresh=True)["separated"] is True
    _admin(f"REVOKE SELECT ON {roles.controls} FROM {roles.reader}")                 # set up for the wrong reader
    assert any("cannot read the assurance controls" in p for p in pg.separation(fresh=True)["problems"])
    assert "failing closed" in forced_review(tmp_path, ["I10"])
    _admin(f"GRANT SELECT ON {roles.controls} TO {roles.reader}")
    assert pg.separation(fresh=True)["separated"] is True and forced_review(tmp_path, ["I10"]) is None
    monkeypatch.setenv("ASSURANCE_DATABASE_URL", APP)                                # the application's own login
    assert any("same role" in p for p in pg.separation(fresh=True)["problems"])


@pytest.mark.parametrize("encrypted", [False, True])
def test_backup_and_restore_bring_the_log_back_with_the_same_chain(roles, tmp_path, encrypted):
    if not shutil.which("psql"):
        pytest.skip("needs psql")           # only psql: the client tools may be newer or older than the server
    if encrypted and not (shutil.which("age") and shutil.which("age-keygen")):
        pytest.skip("needs age")
    scripts = Path(__file__).resolve().parents[2] / "scripts"
    art, out = tmp_path / "art", tmp_path / "backup"
    art.mkdir()
    s = AssuranceStore(art)
    for i in range(3):
        s.append("reverified", _entry(f"e{i}"))
    Controls(art).demote("R07", "seeded", {})
    head = s.verify()["head"]
    env = {**os.environ, "ARTIFACTS": str(art), "DATABASE_URL": "", "ASSURANCE_ADMIN_URL": ADMIN, "BACKUP_AGE_RECIPIENT": ""}
    name = "assurance.tgz"
    if encrypted:
        key = tmp_path / "key.txt"
        subprocess.run(["age-keygen", "-o", str(key)], check=True, capture_output=True)
        public = next(ln.split(": ")[1] for ln in key.read_text().splitlines() if ln.startswith("# public key"))
        env |= {"BACKUP_AGE_RECIPIENT": public, "BACKUP_AGE_IDENTITY": str(key), "BACKUP_ENCRYPT": "required"}
        name = "assurance.tgz.age"
    subprocess.run([str(scripts / "state_backup.sh"), str(out)], env=env, check=True, capture_output=True)
    assert (out / name).stat().st_size > 0 and name in (out / "SHA256SUMS").read_text()
    assert not list(out.glob("*.partial"))
    if encrypted:
        assert not (out / "assurance.tgz").exists() and b"I10" not in (out / name).read_bytes()

    # A new host: the owner sets the schema up from nothing, then restores the rows into it.
    db.close_pools()
    _admin(f'DROP SCHEMA "{roles.schema}" CASCADE')
    env["ARTIFACTS"] = str(tmp_path / "restored")
    not_ready = subprocess.run([str(scripts / "state_restore.sh"), str(out)], env=env, capture_output=True, text=True,
                               check=False)
    assert not_ready.returncode != 0 and "not set up" in not_ready.stderr
    pg.apply_setup(ADMIN, roles.schema, roles.writer, roles.reader)
    pg._adopted.clear()
    assert AssuranceStore(art).entries() == []
    subprocess.run([str(scripts / "state_restore.sh"), str(out)], env=env, check=True, capture_output=True)
    back = AssuranceStore(art)
    assert back.verify() == {"ok": True, "entries": 3, "head": head}
    assert "R07" in forced_review(art, ["R07.9"]) and pg.separation(fresh=True)["separated"] is True
    back.append("reverified", _entry("after-restore"))                               # the chain carries on
    assert back.verify()["entries"] == 4

    again = subprocess.run([str(scripts / "state_restore.sh"), str(out)], env=env, capture_output=True, text=True,
                           check=False)
    assert again.returncode != 0 and "append-only" in again.stderr                   # never over a log with entries
    assert back.verify()["entries"] == 4


# ------------------------------------------------------------------------------------------------ run everywhere

def test_file_mode_says_it_is_not_access_controlled(tmp_path, monkeypatch):
    monkeypatch.delenv("ASSURANCE_DATABASE_URL", raising=False)
    sep = pg.separation()
    assert sep["mode"] == "file" and sep["separated"] is False and "not access-controlled" in sep["problems"][0]
    AssuranceStore(tmp_path).append("reverified", _entry("e1"))
    assert report(tmp_path)["store"]["mode"] == "file"
    ops_alerts.check_integrity(tmp_path, post=lambda *a, **k: None, mailer=lambda *a, **k: None)
    assert "assurance.separation" not in ops_alerts.state(tmp_path)                  # the default is not an alarm


def test_the_owners_command_prints_the_sql_and_refuses_bad_input(capsys, monkeypatch):
    monkeypatch.delenv("ASSURANCE_DATABASE_URL", raising=False)
    monkeypatch.delenv("ASSURANCE_ADMIN_URL", raising=False)
    assert pg.main(["--print", "--writer", "assurance_writer", "--reader", "app", "--schema", "codingict_assurance"]) == 0
    sql = capsys.readouterr().out
    assert 'CREATE SCHEMA IF NOT EXISTS "codingict_assurance";' in sql
    assert 'GRANT SELECT ON "codingict_assurance".log, "codingict_assurance".controls TO "app";' in sql
    assert 'GRANT SELECT, INSERT ON "codingict_assurance".log TO "assurance_writer";' in sql
    assert "password" not in sql.lower()
    assert pg.main(["--print", "--writer", "same", "--reader", "same", "--schema", "s_assurance"]) == 2
    assert "different database roles" in capsys.readouterr().out
    assert pg.main(["--print", "--writer", 'x"; DROP', "--reader", "app", "--schema", "s_assurance"]) == 2
    assert pg.main(["--writer", "w", "--reader", "r", "--schema", "s_assurance"]) == 2     # no owner login given
    assert "ASSURANCE_ADMIN_URL" in capsys.readouterr().out
