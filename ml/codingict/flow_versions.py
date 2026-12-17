"""Version history for flows. A snapshot of the saved flow is kept each time it is overwritten.

Snapshots live in <flows dir>/_versions/<flow id>/<millisecond timestamp>.json, outside the flow
list (which only reads *.json directly in the flows dir). Only the last KEEP are kept. Nothing
here changes how flows run; restoring a version is done by loading it into the editor and saving,
which makes a new snapshot like any other edit."""
from __future__ import annotations

import json
import re
import time
from pathlib import Path

KEEP = 30
_ID = re.compile(r"^[a-z0-9][a-z0-9_-]*$")


def _dir(flows_dir: Path, fid: str) -> Path:
    if not _ID.match(fid):
        raise ValueError("invalid flow id")
    return flows_dir / "_versions" / fid


def snapshot(flows_dir: Path, fid: str, previous_text: str | None) -> None:
    """Keep the flow as it was before this save. No-op when it is unchanged or did not exist."""
    if not previous_text:
        return
    d = _dir(flows_dir, fid)
    d.mkdir(parents=True, exist_ok=True)
    files = sorted(d.glob("*.json"))
    if files and files[-1].read_text() == previous_text:
        return
    ms = int(time.time() * 1000)
    while (d / f"{ms}.json").exists():
        ms += 1
    (d / f"{ms}.json").write_text(previous_text)
    for old in sorted(d.glob("*.json"))[:-KEEP]:
        old.unlink(missing_ok=True)


def list_versions(flows_dir: Path, fid: str) -> list[dict]:
    d = _dir(flows_dir, fid)
    out = []
    for p in sorted(d.glob("*.json"), reverse=True) if d.exists() else []:
        try:
            f = json.loads(p.read_text())
        except ValueError:
            continue
        out.append({"id": p.stem, "saved": int(p.stem) / 1000, "name": f.get("name", fid),
                    "nodes": len(f.get("nodes", [])), "edges": len(f.get("edges", []))})
    return out


def get_version(flows_dir: Path, fid: str, vid: str) -> dict:
    if not vid.isdigit():
        raise ValueError("invalid version id")
    p = _dir(flows_dir, fid) / f"{vid}.json"
    if not p.exists():
        raise FileNotFoundError("version not found")
    return json.loads(p.read_text())
