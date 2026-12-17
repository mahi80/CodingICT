"""Keep clinical note text out of application logs.

Code that handles a note wraps the work in ``protect(note_text)``. Any log record emitted while that
context is active has the protected text replaced before it reaches a handler, including note lines
passed as format arguments or extra fields. ``install()`` hooks the log record factory as well as the
root logger, so loggers configured later (uvicorn, tests) are covered too.
"""

from __future__ import annotations

import logging
import re
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Iterator

REDACTED = "[REDACTED]"
_protected: ContextVar[tuple[str, ...]] = ContextVar("codingict_logsafe_protected", default=())
_INTERNAL = {"name", "msg", "args", "levelname", "levelno", "pathname", "filename", "module", "exc_text",
             "stack_info", "processName", "threadName", "taskName"}
_installed = False


@contextmanager
def protect(*texts: str | None) -> Iterator[None]:
    """Treat these strings (typically a note) as sensitive inside the with-block."""
    secrets: list[str] = []
    for text in texts:
        if not text:
            continue
        secrets.append(text)
        for line in text.splitlines():
            line = line.strip()
            if len(line) < 8:
                continue
            secrets.append(line)
            for part in re.split(r"(?<=[:.;])\s+", line):
                part = part.strip()
                if len(part) >= 8:
                    secrets.append(part)
    token = _protected.set(tuple(dict.fromkeys(secrets)))
    try:
        yield
    finally:
        _protected.reset(token)


def redact(value: object) -> str:
    out = str(value)
    for secret in sorted(_protected.get(), key=len, reverse=True):
        if secret in out:
            out = out.replace(secret, REDACTED)
    return out


def redact_record(record: logging.LogRecord) -> logging.LogRecord:
    record.msg = redact(record.getMessage())
    record.args = ()
    for key, value in list(record.__dict__.items()):
        if key in _INTERNAL or not isinstance(value, str):
            continue
        cleaned = redact(value)
        if cleaned != value:
            record.__dict__[key] = cleaned
    return record


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        redact_record(record)
        return True


def install() -> None:
    global _installed
    if _installed:
        return
    _installed = True
    flt = RedactingFilter()
    previous = logging.getLogRecordFactory()

    def factory(*args, **kwargs) -> logging.LogRecord:
        return redact_record(previous(*args, **kwargs))

    logging.setLogRecordFactory(factory)
    root = logging.getLogger()
    root.addFilter(flt)
    for handler in root.handlers:
        handler.addFilter(flt)
