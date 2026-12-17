import numpy as np
import pytest
from fastapi.testclient import TestClient

from codingict import api, stp
from test_pipeline import pipe, _workspace  # noqa: F401


def test_wilson_interval_widens_with_few_claims():
    lo5, hi5 = stp.wilson(0, 5)
    lo500, hi500 = stp.wilson(0, 500)
    assert lo5 == 0 and hi5 > 0.4 > hi500 and hi500 < 0.01
    assert stp.wilson(0, 0) is None


def test_tier_rule():
    assert stp.tier_of(["I10"], "99213", []) == "low"
    assert stp.tier_of(["I10", "E11.9", "E78.5"], "99213", []) == "medium"
    assert stp.tier_of(["I10"], "99214", []) == "medium"
    assert stp.tier_of(["I10"], "99215", []) == "high"
    assert stp.tier_of(["I10"], "99213", ["conflict"]) == "high"
    assert stp.tier_of(list("ABCDE"), None, []) == "high"


def test_definitions_by_hand():
    class R:  # minimal stand-in for an assembled encounter
        def __init__(s, codes, em, flags):
            s.codes, s.flags = codes, flags
    mk = lambda codes, em, flags=(): {"rules": R(codes, em, list(flags)), "em": em}
    asm = [mk(["I10"], "99213")] * 6 + [mk(["I10"], "99215")] * 2
    correct = np.array([1, 1, 1, 1, 0, 0, 1, 0], dtype=bool)
    scores = np.array([.9, .9, .9, .9, .9, .4, .9, .9])
    hard = np.zeros(8, dtype=bool)
    r = stp.build([None] * 8, asm, scores, hard, correct, 0.5)
    o = r["overall"]
    # auto = all but index 5 -> 7 claims; wrong among them: idx 4 and 7 -> 2 errors; total wrong = 3
    assert (o["auto"], o["errors_auto_processed"], o["wrong_total"]) == (7, 2, 3)
    assert o["coverage"] == pytest.approx(7 / 8) and o["selective_risk"] == pytest.approx(2 / 7)
    assert o["false_accept_rate"] == pytest.approx(2 / 3)
    assert r["tiers"]["low"]["auto"] == 5 and r["tiers"]["high"]["errors_auto_processed"] == 1
    assert o["verdict"] == "above target"


def test_clean_but_tiny_sample_is_unproven():
    r = stp._row(np.ones(10, dtype=bool), np.ones(10, dtype=bool), 0.02)
    assert r["selective_risk"] == 0 and r["verdict"].startswith("unproven")
    r = stp._row(np.ones(500, dtype=bool), np.ones(500, dtype=bool), 0.02)
    assert r["verdict"] == "meets target"


def test_endpoint_computes_and_stores(pipe, tmp_path, monkeypatch):  # noqa: F811
    from codingict.synth import generate
    p, _ = pipe
    ws = _workspace(p, tmp_path)
    mdir = tmp_path / "models" / "test"
    (mdir / "data").mkdir(exist_ok=True)
    import json
    (mdir / "data" / "test.jsonl").write_text("\n".join(json.dumps(_enc_json(e)) for e in generate(60, seed=11)))
    monkeypatch.setattr(api, "ARTIFACTS", tmp_path)
    monkeypatch.setattr(api, "DEFAULT_MODEL", "test")
    monkeypatch.delenv("MULTI_TENANT", raising=False)
    api.ws.cache_clear()
    try:
        c = TestClient(api.app)
        assert c.get("/stp/test").json() == {"stp": None, "job": None}
        assert c.post("/stp/test").status_code == 202
        import time
        for _ in range(120):
            g = c.get("/stp/test").json()
            if (g["job"] or {}).get("status") != "running":
                break
            time.sleep(0.5)
        assert g["job"]["status"] == "done", g
        r = g["stp"]
        assert set(r["tiers"]) <= {"low", "medium", "high"} and r["overall"]["n"] == 60
        assert c.post("/stp/test?target=5").status_code == 422
        assert c.post("/stp/nope").status_code == 404
    finally:
        api.ws.cache_clear()


def _enc_json(e):
    from dataclasses import asdict
    return asdict(e)
