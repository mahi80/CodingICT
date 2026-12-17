"""Several request threads at once, which is what FastAPI's thread pool does when two coders work together.

Runs on whichever database the test run uses: SQLite by default, PostgreSQL when DATABASE_URL is set
(the ml-postgres CI job; conftest.py gives every test its own schema).
"""

from concurrent.futures import ThreadPoolExecutor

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
