"""Routes for the documentation query loop. See queries.py."""
from __future__ import annotations

from fastapi import APIRouter, Header, HTTPException
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from . import queries

router = APIRouter(prefix="/encounters", tags=["queries"])


class Answer(BaseModel):
    reply: str = Field(max_length=queries.MAX_CHARS + 500)


@router.get("/{eid}/query-thread")
async def query_thread(eid: str) -> dict:
    from .api import ws  # late import: api.py includes this router
    try:
        return await run_in_threadpool(queries.thread, ws(), eid)
    except KeyError as e:
        raise HTTPException(404, "unknown encounter") from e


@router.post("/{eid}/query/answer")
async def query_answer(eid: str, body: Answer, x_user_email: str | None = Header(default=None)) -> dict:
    """Attach the provider's reply as an addendum and code the note again as a linked, new encounter."""
    from .api import ws
    try:
        return await run_in_threadpool(queries.answer, ws(), eid, body.reply, x_user_email)
    except KeyError as e:
        raise HTTPException(404, "unknown encounter") from e
    except queries.QueryError as e:
        raise HTTPException(409, str(e)) from e
