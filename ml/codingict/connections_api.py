"""Connections: what this server can exchange with other systems, and the keys of the systems that send documents in.

GET  /connections                     the state of each line, worked out from this server's settings and stores
GET  /connections/samples             synthetic messages to try the document readers on (POST /interop/read, /interop/code)
GET  /connections/keys                the keys of sending systems: names, dates and use, never the key itself
POST /connections/keys {name}         make a key; the reply carries it once, and it cannot be shown again
POST /connections/keys/{id}/revoke    stop a key at once
GET  /connections/received            what came through the door (POST /inbound/documents, /inbound/files): no text

All of it is for admins: it says which settings are set on this server (never their values) and hands out keys.
"""
from __future__ import annotations

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel, Field

from . import connections, integrations

router = APIRouter(prefix="/connections", tags=["connections"])


class NewKey(BaseModel):
    name: str = Field(min_length=1, max_length=120)


def _admin(x_user_email: str | None) -> str:
    from .api import _admin_gate
    _admin_gate(x_user_email)
    return (x_user_email or "local-user").lower()


def _keys():
    from .inbound_api import store
    return store()


@router.get("")
def overview(x_user_email: str | None = Header(default=None)) -> dict:
    from .api import ws
    _admin(x_user_email)
    return connections.overview(ws().root)


@router.get("/samples")
def samples(x_user_email: str | None = Header(default=None)) -> list[dict]:
    from .api import ws
    _admin(x_user_email)
    return connections.samples(ws().root)


@router.get("/keys")
def keys(x_user_email: str | None = Header(default=None)) -> dict:
    _admin(x_user_email)
    from .inbound_api import per_minute
    return {"keys": _keys().keys(), "door": integrations.DOOR, "file_door": integrations.FILE_DOOR,
            "max_in_use": integrations.MAX_ACTIVE, "per_minute": per_minute()}


@router.post("/keys")
def make_key(body: NewKey, x_user_email: str | None = Header(default=None)) -> dict:
    actor = _admin(x_user_email)
    try:
        return _keys().create(body.name, actor)
    except ValueError as e:
        raise HTTPException(409, str(e)) from None


@router.post("/keys/{kid}/revoke")
def revoke_key(kid: str, x_user_email: str | None = Header(default=None)) -> dict:
    actor = _admin(x_user_email)
    try:
        return _keys().revoke(kid, actor)
    except KeyError:
        raise HTTPException(404, "unknown key") from None
    except ValueError as e:
        raise HTTPException(409, str(e)) from None


@router.get("/received")
def received(limit: int = 50, x_user_email: str | None = Header(default=None)) -> dict:
    _admin(x_user_email)
    s = _keys()
    return {"messages": s.received(limit), **s.summary()}
