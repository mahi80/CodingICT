from __future__ import annotations

from fastapi import APIRouter, HTTPException

from . import flow_versions

router = APIRouter(prefix="/flows", tags=["flows"])


def _dir():
    from .api import ws  # late import: api.py includes this router
    return ws().flows_dir


@router.get("/{fid}/versions")
def versions(fid: str) -> dict:
    try:
        return {"items": flow_versions.list_versions(_dir(), fid)}
    except ValueError as e:
        raise HTTPException(404, str(e)) from e


@router.get("/{fid}/versions/{vid}")
def version(fid: str, vid: str) -> dict:
    try:
        return {"flow": flow_versions.get_version(_dir(), fid, vid)}
    except (ValueError, FileNotFoundError) as e:
        raise HTTPException(404, str(e)) from e
