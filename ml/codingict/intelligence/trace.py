"""A trace of one orchestrated task: every tool call with its input, output or error, timing and the deciding rule."""
from __future__ import annotations

import json
import time
import uuid
from typing import Any


class Trace:
    def __init__(self, task: str, actor: str, case_id: str | None = None):
        self.id = f"trace-{uuid.uuid4().hex[:12]}"
        self.task, self.actor, self.case_id = task, actor, case_id
        self.started = time.time()
        self.steps: list[dict[str, Any]] = []
        self.decision: dict[str, Any] | None = None
        self.planner: dict[str, Any] | None = None

    def step(self, tool: str, side_effect: str, inp: dict, *, out: Any = None, error: dict | None = None,
             ms: float = 0.0, attempt: int = 1) -> None:
        self.steps.append({"tool": tool, "side_effect": side_effect, "input": inp, "output": out, "error": error,
                           "ms": round(ms, 1), "attempt": attempt, "at": time.time()})

    def decide(self, decision: str, reasons: list[str], basis: list[str] | None = None) -> None:
        self.decision = {"decision": decision, "reasons": reasons, "basis": basis or [], "at": time.time()}

    def to_dict(self) -> dict:
        return {"id": self.id, "task": self.task, "actor": self.actor, "case_id": self.case_id,
                "started": self.started, "planner": self.planner, "steps": self.steps, "decision": self.decision}

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), default=str)
