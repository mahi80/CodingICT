"""POST /assistant/chat. Read-only: the assistant proposes actions, the browser performs them."""
from __future__ import annotations

from fastapi import APIRouter
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, Field

from . import assistant

router = APIRouter(prefix="/assistant", tags=["assistant"])


class ChatRequest(BaseModel):
    message: str = Field(max_length=20000)
    encounter_id: str | None = Field(default=None, max_length=80)


@router.post("/chat")
async def chat(req: ChatRequest) -> dict:
    from .api import ws  # late import: api.py includes this router
    return await run_in_threadpool(assistant.reply, ws(), req.message, req.encounter_id)
