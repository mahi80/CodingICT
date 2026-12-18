"""Keep clinical note text out of application logs.

Code that handles a note wraps the work in ``protect(note_text)``. Any log record emitted while that
context is active has the protected text replaced before it reaches a handler, including note lines
passed as format arguments or extra fields. ``install()`` hooks the log record factory as well as the
root logger, so loggers configured later (uvicorn, tests) are covered too.

The server's own request log (``uvicorn.access``) is kept to the path: what follows the "?" in an address
is dropped before the line is written. Query strings carry search words, and used to carry the names of
uploaded files, which often hold a patient's name or number.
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


def _redact_args(args):
    if isinstance(args, tuple):
        return tuple(redact(a) if isinstance(a, str) or redact(a) != str(a) else a for a in args)
    if isinstance(args, dict):
        return {k: (redact(v) if isinstance(v, str) or redact(v) != str(v) else v) for k, v in args.items()}
    return args


def redact_record(record: logging.LogRecord) -> logging.LogRecord:
    if not _protected.get():
        return record  # nothing to hide: leave msg and args as they are, so formatters that read args still work
    # Keep the shape of args (uvicorn's access formatter unpacks them) and redact each one. If a protected text still
    # shows in the formatted message (it spans the template and an argument), flatten to the redacted message.
    msg, args = record.msg, record.args
    record.msg = redact(msg) if isinstance(msg, str) else msg
    record.args = _redact_args(args) if args else args
    try:
        flat = record.getMessage()
        if redact(flat) != flat:
            raise ValueError
    except Exception:  # noqa: BLE001 - any formatting failure falls back to the safe flat form
        record.msg, record.args = msg, args
        try:
            record.msg = redact(record.getMessage())
        except Exception:  # noqa: BLE001
            record.msg = redact(msg)
        record.args = ()
    for key, value in list(record.__dict__.items()):
        if key in _INTERNAL or not isinstance(value, str):
            continue
        cleaned = redact(value)
        if cleaned != value:
            record.__dict__[key] = cleaned
    return record


QUERY_DROPPED = "?..."      # what a request log line shows where the query string was


def drop_query(record: logging.LogRecord) -> logging.LogRecord:
    """A uvicorn request-log record with its address cut at the "?". Its arguments are
    (client, method, address, HTTP version, status); the shape is kept, because uvicorn's formatter unpacks it."""
    args = record.args
    if record.name == "uvicorn.access" and isinstance(args, tuple) and len(args) >= 3 and isinstance(args[2], str) \
            and "?" in args[2]:
        record.args = (*args[:2], args[2].split("?", 1)[0] + QUERY_DROPPED, *args[3:])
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
        return redact_record(drop_query(previous(*args, **kwargs)))

    logging.setLogRecordFactory(factory)
    root = logging.getLogger()
    root.addFilter(flt)
    for handler in root.handlers:
        handler.addFilter(flt)
