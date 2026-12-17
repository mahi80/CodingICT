"""Outbox and signed webhooks (implementation plan, package 6).

A finalized claim is written to a durable outbox row first; a worker sends it later, signs every request, retries with
backoff, reclaims sends that were cut off by a crash, and parks a message it cannot deliver in a dead-letter state for a
person. The same Idempotency-Key is sent on every attempt, so a receiver that honours it books the claim exactly once.
"""
from .outbox import Outbox, NotApproved  # noqa: F401
from .sign import sign, verify, ReplayGuard  # noqa: F401
from .worker import run_once  # noqa: F401
