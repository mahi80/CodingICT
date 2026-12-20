"""Several request threads at once, which is what FastAPI's thread pool does when two coders work together.

Runs on whichever database the test run uses: SQLite by default, PostgreSQL when DATABASE_URL is set
(the ml-postgres CI job; conftest.py gives every test its own schema).
"""

from concurrent.futures import ThreadPoolExecutor

import pytest

from codingict.users import UserStore
from test_pipeline import _workspace, pipe  # noqa: F401  (fixture reuse)


def _always_review(ws):
    flow = ws.get_flow("autonomous-coding")
    next(n for n in flow["nodes"] if n["type"] == "route.automl")["config"]["threshold"] = 1.01
    flow["id"], flow["name"] = "always-review", "Always review"
    ws.save_flow(flow)
    return "always-review"


def test_many_request_threads_at_once(pipe, tmp_path):  # noqa: F811
    p, encs = pipe
    ws = _workspace(p, tmp_path)
    review_flow = _always_review(ws)

    def session(i):
        out = ws.submit(encs[i % len(encs)].text, review_flow if i % 2 else "autonomous-coding",
                        actor=f"u{i % 4}@example.com")
        ws.encounters("pending_review")
        ws.stats()
        ws.audit(out["encounter_id"])
        return out

    with ThreadPoolExecutor(8) as ex:
        outs = list(ex.map(session, range(40)))
    assert len({o["encounter_id"] for o in outs}) == 40
    assert len(ws.encounters(limit=1000)) == 40
    pending = [o["encounter_id"] for o in outs if o["status"] == "pending_review"]
    assert len(pending) >= 20

    def approve(args):
        eid, who = args
        try:
            return ws.review(eid, "approve", reviewer=who)["status"]
        except ValueError as e:  # the API answers HTTP 409
            return str(e)

    with ThreadPoolExecutor(8) as ex:  # two coders press Approve on every waiting encounter at the same moment
        results = list(ex.map(approve, [(eid, who) for eid in pending for who in ("a@example.com", "b@example.com")]))
    assert results.count("finalized") == len(pending)
    assert sum("not waiting for review" in r for r in results) == len(pending)
    assert ws.feedback_path.read_text().count("\n") == len(pending)  # one feedback row per encounter, never two
    for eid in pending:
        assert [e["event_type"] for e in ws.audit(eid)].count("HumanReviewCompleted") == 1


def test_paused_encounter_survives_a_restart(pipe, tmp_path):  # noqa: F811
    from codingict.graph import Workspace

    p, encs = pipe
    ws = _workspace(p, tmp_path)
    out = ws.submit(encs[1].text, _always_review(ws), actor="coder@example.com")
    assert out["status"] == "pending_review"

    ws2 = Workspace(tmp_path, default_model="test")  # what a restarted API builds from the same storage
    assert ws2.view(out["encounter_id"])["status"] == "pending_review"
    assert ws2.encounters("pending_review")[0]["encounter_id"] == out["encounter_id"]
    assert ws2.review(out["encounter_id"], "approve", reviewer="coder@example.com")["status"] == "finalized"
    assert abs(ws2.encounters("finalized")[0]["created"] - ws.encounters("finalized")[0]["created"]) < 1e-3


def test_first_sign_in_arriving_on_several_requests(tmp_path, monkeypatch):
    monkeypatch.setenv("ADMIN_EMAILS", "admin@example.com")
    us = UserStore(tmp_path / "u.sqlite")
    with ThreadPoolExecutor(8) as ex:
        rows = list(ex.map(lambda _: us.login("New.Person@example.com", "N", "google", True), range(16)))
    assert {r["status"] for r in rows} == {"pending"}
    assert [u["email"] for u in us.all()] == ["new.person@example.com"]
    assert us.decide("new.person@example.com", "approved", "admin@example.com")["status"] == "approved"
    assert us.pending_count() == 0


def test_two_first_requests_at_the_same_moment_build_the_workspace_once(tmp_path, monkeypatch):
    """A workspace is built on first use. Two requests arriving together on a fresh server each built one: the
    second read the list of seeded flows while the first was writing it, or found the database locked, and the
    request failed. Found when uploads moved to worker threads (task list item 96)."""
    import threading
    import time

    from codingict import api

    built, most, inside = [], [0], [0]
    guard = threading.Lock()

    class Slow(api.Workspace):
        def __init__(self, *a, **kw):
            with guard:
                built.append(kw.get("tenant") or "shared")
                inside[0] += 1
                most[0] = max(most[0], inside[0])
            time.sleep(0.05)                      # long enough for the others to arrive
            try:
                super().__init__(*a, **kw)
            finally:
                with guard:
                    inside[0] -= 1

    monkeypatch.setattr(api, "Workspace", Slow)
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path)
    api.ws.cache_clear()
    try:
        together = threading.Barrier(8)

        def first_request(_):
            together.wait(10)
            return api.ws()

        with ThreadPoolExecutor(8) as pool:
            got = list(pool.map(first_request, range(8)))
        assert built == ["shared"] and len({id(w) for w in got}) == 1

        # The same for a workspace of its own: one build for each organisation, however many ask at once.
        together = threading.Barrier(8)

        def first_request_of(tenant):
            together.wait(10)
            return api._tenant_ws(tenant)

        with ThreadPoolExecutor(8) as pool:
            got = list(pool.map(first_request_of, ["alpha-example", "beta-example"] * 4))
        assert sorted(built[1:]) == ["alpha-example", "beta-example"]
        assert len({id(w) for w in got}) == 2 and most[0] == 1
    finally:
        api.ws.cache_clear()


def test_a_new_sqlite_file_opened_by_several_threads_at_once(tmp_path, monkeypatch):
    """Without a database server each store is a SQLite file, made when first used. Two requests that opened a new
    file at the same moment both switched it to write-ahead logging, and one of them found it locked. Found with
    the workspace test above (task list item 96). PostgreSQL has no such file.

    The two had to meet within microseconds, so the switch is slowed here to make them meet every time."""
    import sqlite3
    import threading
    import time

    from codingict import db

    switching, most = [0], [0]
    guard = threading.Lock()
    connect = sqlite3.connect

    class Slow:
        def __init__(self, real):
            self.real = real

        def execute(self, sql, *a):
            if not sql.startswith("PRAGMA journal_mode"):
                return self.real.execute(sql, *a)
            with guard:
                switching[0] += 1
                most[0] = max(most[0], switching[0])
            try:
                time.sleep(0.02)
                return self.real.execute(sql, *a)
            finally:
                with guard:
                    switching[0] -= 1

        def __getattr__(self, name):
            return getattr(self.real, name)

    monkeypatch.setattr(db.sqlite3, "connect", lambda *a, **kw: Slow(connect(*a, **kw)))
    monkeypatch.delenv("DATABASE_URL", raising=False)
    together = threading.Barrier(8)

    def open_it(_):
        together.wait(10)
        store = db.DB(tmp_path / "store.sqlite", url="")
        store.execute("create table if not exists t (x integer)")
        return store

    with ThreadPoolExecutor(8) as pool:
        assert len(list(pool.map(open_it, range(8)))) == 8        # none of them found the file locked
    assert most[0] == 1                                           # and no two switched it at the same time


BUILDERS = [                                      # module, cached builder, the class it builds, its arguments
    ("codingict.api", "_shared_ws", "Workspace", lambda root: ()),
    ("codingict.api", "_tenant_ws", "Workspace", lambda root: ("alpha-example",)),
    ("codingict.api", "users", "UserStore", lambda root: ()),
    ("codingict.tpa_api", "_claims", "Claims", lambda root: (str(root),)),
    ("codingict.rcm_api", "_store", "UsClaims", lambda root: (str(root),)),
    ("codingict.outbox_api", "_box", "Outbox", lambda root: (str(root),)),
    ("codingict.integrations", "store_for", "Integrations", lambda root: (str(root),)),
    ("codingict.tenants_api", "directory", "TenantDirectory", lambda root: ()),
    ("codingict.customer_config.apply", "_registry", "ConfigRegistry", lambda root: (str(root),)),
]


@pytest.mark.parametrize("module, builder, cls, args", BUILDERS, ids=[f"{m.split('.')[-1]}.{b}" for m, b, _, _ in BUILDERS])
def test_a_store_that_several_first_requests_ask_for_is_built_once(tmp_path, monkeypatch, module, builder, cls, args):
    """Every store kept for the life of the process is built by the first request that needs it. The cache it is
    kept in did not stop a second request, arriving at the same moment, from building another (once.py)."""
    import importlib
    import threading
    import time

    from codingict import api

    mod = importlib.import_module(module)
    built = []

    class Slow(getattr(mod, cls)):
        def __init__(self, *a, **kw):
            built.append(1)
            time.sleep(0.05)                      # long enough for the others to arrive
            super().__init__(*a, **kw)

    monkeypatch.setattr(mod, cls, Slow)
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path)
    (tmp_path / "models").mkdir()                 # every server has it; an organisation's workspace links to it
    get = getattr(mod, builder)
    get.cache_clear()
    try:
        together = threading.Barrier(8)

        def first_request(_):
            together.wait(10)
            return get(*args(tmp_path))

        with ThreadPoolExecutor(8) as pool:
            got = list(pool.map(first_request, range(8)))
        assert len(built) == 1 and len({id(x) for x in got}) == 1
    finally:
        get.cache_clear()


def test_a_stores_tables_are_set_up_once_when_two_first_requests_meet(tmp_path):
    """On PostgreSQL a store creates its tables once for each process (`DB.setup_once`). Two first requests at the
    same moment both did, and on a schema that did not have the tables yet the second failed with a duplicate key
    in PostgreSQL's own catalogue. Shown here without a server: the set-up itself is slowed and counted."""
    import threading
    import time

    from codingict import db

    store = db.DB(tmp_path / "s.sqlite", url="")
    store.kind, store.url, store.schema = "postgres", "postgresql://example.invalid/x", f"s_{id(store)}"
    made = []

    def make():
        made.append(1)
        time.sleep(0.05)

    together = threading.Barrier(8)

    def first_request(_):
        together.wait(10)
        store.setup_once("readings", make)

    with ThreadPoolExecutor(8) as pool:
        list(pool.map(first_request, range(8)))
    assert made == [1]
    store.setup_once("readings", make)            # and never again in this process
    assert made == [1]


def test_building_one_store_does_not_hold_up_requests_for_another(tmp_path, monkeypatch):
    """One lock for each thing that is built, not one for all: while one workspace's claims store is being built
    (a slow database, say), another workspace's is built and used, and the server's own workspace still answers."""
    import threading

    from codingict import api, tpa_api

    waiting, go = threading.Event(), threading.Event()
    slow_root, other_root = str(tmp_path / "a"), str(tmp_path / "b")

    class SlowForA(tpa_api.Claims):
        def __init__(self, path, *a, **kw):
            if str(path).startswith(slow_root):
                waiting.set()
                go.wait(20)
            super().__init__(path, *a, **kw)

    monkeypatch.setattr(tpa_api, "Claims", SlowForA)
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path)
    (tmp_path / "models").mkdir()
    api.ws.cache_clear(); tpa_api._claims.cache_clear()
    try:
        shared = api._shared_ws()
        with ThreadPoolExecutor(4) as pool:
            slow = pool.submit(tpa_api._claims, slow_root)
            assert waiting.wait(10)                               # that store is in the middle of being built
            assert pool.submit(api._shared_ws).result(5) is shared
            other = pool.submit(tpa_api._claims, other_root).result(5)
            again = pool.submit(tpa_api._claims, slow_root)       # the same one: this request does wait
            assert not again.done()
            go.set()
            assert again.result(10) is slow.result(10) and other is not slow.result()
    finally:
        go.set()
        api.ws.cache_clear(); tpa_api._claims.cache_clear()
