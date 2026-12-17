import json

import pytest
from fastapi.testclient import TestClient

from codingict import flow_versions
from codingict.api import app

FLOW = {"name": "Version test", "description": "", "settings": {},
        "nodes": [{"id": "note", "type": "input.note", "position": {"x": 0, "y": 0}, "config": {}},
                  {"id": "claim", "type": "output.claim", "position": {"x": 300, "y": 0}, "config": {}}], "edges": []}


def test_unit_snapshot_dedupe_and_cap(tmp_path):
    flow_versions.snapshot(tmp_path, "f", None)                      # nothing to keep
    assert flow_versions.list_versions(tmp_path, "f") == []
    for i in range(flow_versions.KEEP + 5):
        flow_versions.snapshot(tmp_path, "f", json.dumps({"name": f"v{i}", "nodes": [], "edges": []}))
    items = flow_versions.list_versions(tmp_path, "f")
    assert len(items) == flow_versions.KEEP and items[0]["name"] == f"v{flow_versions.KEEP + 4}"
    last = (tmp_path / "_versions" / "f" / f"{items[0]['id']}.json").read_text()
    flow_versions.snapshot(tmp_path, "f", last)                      # same as newest: skipped
    assert len(flow_versions.list_versions(tmp_path, "f")) == flow_versions.KEEP


def test_ids_are_checked(tmp_path):
    with pytest.raises(ValueError):
        flow_versions.list_versions(tmp_path, "../etc")
    with pytest.raises(ValueError):
        flow_versions.get_version(tmp_path, "f", "../x")


def test_http_history_follows_saves():
    c = TestClient(app)
    fid = c.post("/flows", json=FLOW).json()["flow"]["id"]
    assert c.get(f"/flows/{fid}/versions").json()["items"] == []
    c.put(f"/flows/{fid}", json={**FLOW, "description": "second"})     # first overwrite keeps the original
    c.put(f"/flows/{fid}", json={**FLOW, "description": "third"})
    items = c.get(f"/flows/{fid}/versions").json()["items"]
    assert len(items) == 2
    old = c.get(f"/flows/{fid}/versions/{items[-1]['id']}").json()["flow"]
    assert old["description"] == "" and c.get(f"/flows/{fid}/versions/999").status_code == 404
    c.delete(f"/flows/{fid}")
