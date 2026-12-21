"""Secure intake: type and size checks, a malware-scan hook, the source hash, and a write-once copy of the original.

Nothing is stored for a rejected file. The malware scanner is a hook (`CODINGICT_MALWARE_SCANNER=clamd` uses a clamd
socket at CLAMD_SOCKET); with no scanner the result says "not_scanned" so a person can see it was not checked.
"""
from __future__ import annotations

import hashlib
import os
import socket
import stat
from pathlib import Path

from ..intake import MAX_BYTES, IntakeError, sniff

ALLOWED = {"pdf", "docx", "xlsx", "png", "jpeg", "tiff", "txt"}
_EXT = {"pdf": {".pdf"}, "docx": {".docx"}, "xlsx": {".xlsx", ".xlsm"}, "png": {".png"}, "jpeg": {".jpg", ".jpeg"}, "tiff": {".tif", ".tiff"},
        "txt": {".txt", ".text", ""}}
_EICAR = b"EICAR-STANDARD-ANTIVIRUS-TEST-FILE"


class Rejected(ValueError):
    pass


def _clamd(data: bytes) -> str:
    path = os.environ.get("CLAMD_SOCKET", "/var/run/clamav/clamd.ctl")
    s = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    s.settimeout(30)
    s.connect(path)
    s.sendall(b"zINSTREAM\0")
    for i in range(0, len(data), 8192):
        chunk = data[i:i + 8192]
        s.sendall(len(chunk).to_bytes(4, "big") + chunk)
    s.sendall(b"\0\0\0\0")
    reply = s.recv(4096).decode(errors="replace")
    s.close()
    return "clean" if reply.rstrip("\0").endswith("OK") else "infected"


def scan(data: bytes) -> str:
    """clean | infected | not_scanned. The EICAR test string is always caught, so the hook can be tested."""
    if _EICAR in data:
        return "infected"
    if os.environ.get("CODINGICT_MALWARE_SCANNER") == "clamd":
        return _clamd(data)
    return "not_scanned"


def check(data: bytes, filename: str = "") -> dict:
    if not data:
        raise Rejected("The file is empty.")
    if len(data) > MAX_BYTES:
        raise Rejected(f"The file is larger than {MAX_BYTES // (1024 * 1024)} MB.")
    try:
        kind = sniff(data, filename)
    except IntakeError as e:
        raise Rejected(str(e)) from e
    if kind not in ALLOWED:
        raise Rejected(f"{kind.upper()} files are not accepted here.")
    ext = Path(filename).suffix.lower()
    if filename and kind != "txt" and ext not in _EXT[kind]:
        raise Rejected(f"The file name says {ext or 'no type'} but the content is {kind.upper()}.")
    if kind == "txt" and ext in {e for k, v in _EXT.items() if k != "txt" for e in v}:
        raise Rejected(f"The file name says {ext} but the content is plain text.")
    verdict = scan(data)
    if verdict == "infected":
        raise Rejected("The malware scan flagged this file.")
    return {"kind": kind, "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data), "malware_scan": verdict}


def store_original(root: Path, data: bytes, sha256: str) -> Path:
    """Write once under <root>/originals/<aa>/<sha256>; read-only afterwards. Same bytes again reuse the file."""
    p = Path(root) / "originals" / sha256[:2] / sha256
    if p.exists():
        if hashlib.sha256(p.read_bytes()).hexdigest() != sha256:
            raise RuntimeError(f"stored original {sha256} no longer matches its hash")
        return p
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_bytes(data)
    tmp.replace(p)
    p.chmod(stat.S_IRUSR | stat.S_IRGRP)
    return p
