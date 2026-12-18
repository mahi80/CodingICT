"""Types shared by the orchestration layer: decision states and the contract every tool declares."""
from __future__ import annotations

from enum import Enum
from typing import Any, Callable

from pydantic import BaseModel, ConfigDict, Field


class Decision(str, Enum):
    """Where a piece of work stands. High model confidence is never the same as authorisation."""
    APPROVED_FOR_CODER_REVIEW = "APPROVED_FOR_CODER_REVIEW"
    READY_FOR_AUTHORIZED_WORKFLOW = "READY_FOR_AUTHORIZED_WORKFLOW"
    NEEDS_DOCUMENTATION = "NEEDS_DOCUMENTATION"
    NEEDS_CLINICAL_CLARIFICATION = "NEEDS_CLINICAL_CLARIFICATION"
    NEEDS_POLICY_REVIEW = "NEEDS_POLICY_REVIEW"
    NEEDS_HUMAN_APPROVAL = "NEEDS_HUMAN_APPROVAL"
    REJECTED_BY_VALIDATION = "REJECTED_BY_VALIDATION"
    INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"


class SideEffect(str, Enum):
    READ = "read"      # looks things up; safe to retry and replay
    DRAFT = "draft"    # produces a proposal a person must accept; stores nothing outside the trace
    COMMIT = "commit"  # changes a record or sends something; needs permission, idempotency key and approval


class ToolError(Exception):
    """Taxonomy: kind is one of invalid_input, not_permitted, precondition_failed, timeout, upstream, internal."""

    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind


class ToolSpec(BaseModel):
    model_config = ConfigDict(arbitrary_types_allowed=True, frozen=True)

    name: str = Field(pattern=r"^[a-z][a-z0-9_]{2,60}$")
    description: str
    input_model: type[BaseModel]
    output_model: type[BaseModel]
    permission: str = "read"                     # the role permission (users.PERMISSIONS) a caller must hold
    side_effect: SideEffect = SideEffect.READ
    markets: tuple[str, ...] = ("US", "IN")
    preconditions: tuple[str, ...] = ()
    postconditions: tuple[str, ...] = ()
    timeout_s: float = 10.0
    retries: int = 0                             # only READ tools may retry
    idempotent: bool = True
    audit_event: str = "tool.called"
    fn: Callable[..., Any]
