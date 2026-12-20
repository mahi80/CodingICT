"""Drift monitoring (drift.py): the last days against the weeks before, on what each encounter already recorded."""
from __future__ import annotations

import json
import random
import uuid

import pytest
from fastapi.testclient import TestClient

from codingict import api, drift, ops_alerts
from test_pipeline import _workspace, pipe  # noqa: F401  (fixture reuse)

NOW = 1_800_000_000.0
DAY = 86400.0


def _add(ws, at: float, *, score: float, decision: str = "review", codes=("E11.9", "I10"), specialty: str = "endocrine",
         action: str | None = None) -> None:
    eid = f"enc-{uuid.uuid4().hex[:10]}"
    ws.conn.execute("INSERT INTO encounters (id, created, flow_id, specialty, status, decision, router_score, n_codes, "
                    "queue, preview, tenant_id) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (eid, at, "autonomous-coding", specialty, "finalized", decision, score, len(codes), None, "", ws.tenant))
    rows = [("CodingValidationCompleted", {"decision": decision, "codes": list(codes), "router_score": score})]
    if action:
        rows.append(("HumanReviewCompleted", {"action": action}))
    for kind, payload in rows:
        ws.conn.execute("INSERT INTO events (event_id, encounter_id, event_type, occurred_at, producer, actor, payload, "
                        "versions, tenant_id) VALUES (?,?,?,?,?,?,?,?,?)",
                        (f"evt-{uuid.uuid4().hex}", eid, kind, at, "test", None, json.dumps(payload), "{}", ws.tenant))
    ws.conn.commit()


def _fill(ws, n: int, start: float, end: float, rng: random.Random, **kw) -> None:
    for _ in range(n):
        spread = {k: (v(rng) if callable(v) else v) for k, v in kw.items()}
        _add(ws, rng.uniform(start, end), **spread)


@pytest.fixture
def ws(pipe, tmp_path):  # noqa: F811
    return _workspace(pipe[0], tmp_path)


def _by_key(out):
    return {s["key"]: s for s in out["signals"]}


def test_too_few_encounters_says_so_and_judges_nothing(ws):
    _fill(ws, 10, NOW - 20 * DAY, NOW - 8 * DAY, random.Random(1), score=0.9)
    out = drift.measure(ws, now=NOW)
    assert out["status"] == "not_enough"
    assert all(s["status"] == "not_enough" and "needs" in s["detail"] for s in out["signals"])
    assert "needs 30" in out["signals"][0]["detail"] and "needs 20" in _by_key(out)["override_rate"]["detail"]


def test_the_same_traffic_before_and_after_is_steady(ws):
    rng = random.Random(2)
    same = dict(score=lambda r: r.uniform(0.6, 1.0), decision=lambda r: "auto" if r.random() < 0.5 else "review",
                action=lambda r: "edit" if r.random() < 0.1 else "approve")
    _fill(ws, 400, NOW - 35 * DAY, NOW - 7 * DAY, rng, **same)
    _fill(ws, 100, NOW - 7 * DAY, NOW, rng, **same)
    out = drift.measure(ws, now=NOW)
    assert out["status"] == "ok", [(s["key"], s.get("value")) for s in out["signals"]]


def test_a_shift_in_each_signal_is_seen_and_named(ws):
    rng = random.Random(3)
    _fill(ws, 300, NOW - 35 * DAY, NOW - 7 * DAY, rng, score=lambda r: r.uniform(0.8, 1.0), decision="auto",
          codes=("E11.9", "I10"), specialty="endocrine", action="approve")
    _fill(ws, 100, NOW - 7 * DAY, NOW, rng, score=lambda r: r.uniform(0.2, 0.6), decision="review",
          codes=("M17.11", "M25.561", "Z96.651", "I10"), specialty="orthopedics",
          action=lambda r: "edit" if r.random() < 0.4 else "approve")
    s = _by_key(drift.measure(ws, now=NOW))
    assert {k for k, v in s.items() if v["status"] == "alert"} == {"router_confidence", "auto_rate", "override_rate",
                                                                    "specialty_mix", "code_mix", "codes_per_claim"}
    assert "orthopedics" in s["specialty_mix"]["detail"] and "E11 -50%" in s["code_mix"]["detail"]
    assert s["auto_rate"]["value"] == -100.0 and s["router_confidence"]["value"] > 0.25
    assert drift.measure(ws, now=NOW)["status"] == "alert"


def test_a_moderate_shift_is_watch_not_alert():
    assert drift._status(0.12, 0.10, 0.25) == "watch" and drift._status(0.3, 0.10, 0.25) == "alert"
    assert drift._status(-7, 5, 10) == "watch" and drift._status(4, 5, 10) == "ok"
    same = [i / 100 for i in range(100)]
    assert drift.psi(same, same) < 1e-9
    assert drift.tvd(drift.Counter(a=1), drift.Counter(b=1)) == 1.0


def test_only_the_last_window_counts_as_recent_and_older_traffic_is_left_out(ws):
    rng = random.Random(4)
    _fill(ws, 200, NOW - 90 * DAY, NOW - 40 * DAY, rng, score=0.1, specialty="psychiatry")   # before the baseline
    _fill(ws, 100, NOW - 35 * DAY, NOW - 7 * DAY, rng, score=lambda r: r.uniform(0.6, 1.0))
    _fill(ws, 60, NOW - 7 * DAY, NOW, rng, score=lambda r: r.uniform(0.6, 1.0))
    s = _by_key(drift.measure(ws, now=NOW))
    assert s["specialty_mix"]["n_baseline"] == 100 and s["specialty_mix"]["status"] == "ok"


def test_an_alert_goes_to_operations_and_a_steady_signal_raises_nothing(ws, monkeypatch):
    raised = []
    monkeypatch.setattr(ops_alerts, "raise_alert", lambda root, key, sev, title, detail, src, **k: raised.append((key, src)))
    rng = random.Random(5)
    _fill(ws, 100, NOW - 35 * DAY, NOW - 7 * DAY, rng, score=lambda r: r.uniform(0.8, 1.0), specialty="endocrine")
    _fill(ws, 60, NOW - 7 * DAY, NOW, rng, score=lambda r: r.uniform(0.8, 1.0), specialty="cardiology")
    out = drift.check(ws, now=NOW)
    assert raised == [("drift.specialty_mix", "drift")]
    assert out["status"] == "alert"                       # the worst signal decides the overall state


def test_another_tenants_encounters_are_not_counted(ws):
    rng = random.Random(6)
    _fill(ws, 100, NOW - 35 * DAY, NOW - 7 * DAY, rng, score=0.9)
    from codingict.graph import Workspace
    other = Workspace(ws.root, default_model="test", tenant="someone-else")   # its own connection, under its own tenant
    _fill(other, 100, NOW - 7 * DAY, NOW, rng, score=0.1)
    s = _by_key(drift.measure(ws, now=NOW))
    assert s["router_confidence"]["n_recent"] == 0


def test_the_settings_change_the_windows(ws, monkeypatch):
    monkeypatch.setenv("CODINGICT_DRIFT_DAYS", "3,10")
    monkeypatch.setenv("CODINGICT_DRIFT_MIN", "5")
    out = drift.measure(ws, now=NOW)
    assert (out["recent_days"], out["baseline_days"]) == (3, 10) and "needs 5" in out["signals"][0]["detail"]


def test_the_endpoints(tmp_path, monkeypatch):
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path)
    api.ws.cache_clear()
    c = TestClient(api.app)
    out = c.get("/assurance/drift").json()
    assert out["status"] == "not_enough" and len(out["signals"]) == 6
    assert c.post("/assurance/drift/check").status_code == 200
    api.ws.cache_clear()
