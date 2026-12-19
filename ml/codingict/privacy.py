"""Security and privacy pack: threat model, data-flow inventory, PHI-safe log checks and retention.

The threat model and data-flow inventory are plain data so the API, docs and tests read the same facts.
The log check flags direct identifiers (and caller-supplied protected note text) without echoing the
matched values back into its report. Retention only ever touches the managed directories listed in
``DEFAULT_RETENTION_DAYS``; everything else needs an operator's explicit deletion decision.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_RETENTION_DAYS = {"originals": 365, "jobs": 30, "e2e": 30, "datasets": 180}
_RETENTION_DESC = {
    "originals": "write-once upload originals under originals/<aa>/<sha256>",
    "jobs": "training/RL job metadata, logs and exit codes under jobs/",
    "e2e": "end-to-end run context files under e2e/",
    "datasets": "uploaded training datasets and summaries under datasets/",
}

# State stores kept until an operator deletes them or a backup expires. One row per store so docs can list them.
STATE_STORES = (
    {"name": "encounters, audit events, checkpoints", "module": "graph.py, db.py",
     "store": "PostgreSQL when DATABASE_URL is set, else artifacts/workflow.sqlite"},
    {"name": "sign-in approvals and roles", "module": "users.py", "store": "PostgreSQL or artifacts/users.sqlite"},
    {"name": "organisations, memberships, service accounts", "module": "orgs.py",
     "store": "PostgreSQL or artifacts/orgs.sqlite"},
    {"name": "intake cases", "module": "ingest/assemble.py",
     "store": "PostgreSQL table intake_cases when DATABASE_URL is set, else artifacts/cases.sqlite"},
    {"name": "TPA claims, their events and outbox", "module": "tpa/claims.py",
     "store": "PostgreSQL tables tpa_claims, tpa_events, tpa_outbox when DATABASE_URL is set, else artifacts/tpa.sqlite"},
    {"name": "US claims, their files and outbox", "module": "rcm/claims.py",
     "store": "PostgreSQL tables us_claims, us_events, us_files, us_outbox, us_seq, us_inbound when DATABASE_URL is set, "
              "else artifacts/us_claims.sqlite"},
    {"name": "sent TPA alerts", "module": "tpa/alerts.py",
     "store": "PostgreSQL table tpa_alerts_sent when DATABASE_URL is set, else artifacts/alerts.sqlite"},
    {"name": "claim outbox", "module": "outbox/outbox.py",
     "store": "PostgreSQL table billing_outbox when DATABASE_URL is set, else artifacts/outbox.sqlite"},
    {"name": "keys of sending systems (hashes only) and the record of what they sent (no text; a file's name is kept)",
     "module": "integrations.py",
     "store": "PostgreSQL tables integration_keys, inbound_messages when DATABASE_URL is set, else "
              "artifacts/integrations.sqlite"},
    {"name": "QA audit sample", "module": "qa.py",
     "store": "PostgreSQL table qa_items when DATABASE_URL is set, else artifacts/qa.sqlite; audits also in "
              "artifacts/qa_audits.jsonl"},
    {"name": "coder feedback", "module": "graph.py", "store": "artifacts/feedback.jsonl"},
    {"name": "models, flows, champion, policies and rules", "module": "graph.py, policies/",
     "store": "files under artifacts/ and data/policies/"},
)

THREAT_MODEL = (
    {"id": "T01", "threat": "Clinical note text or a direct identifier reaches application or job logs",
     "surface": "API logs, uvicorn logs, job logs", "mitigation": "logsafe.protect() around note work, "
     "logsafe.install() redaction filter, no query string in the request log, an upload's file name sent in a "
     "header, privacy.scan_text/audit_logs checks",
     "status": "implemented", "evidence": "ml/codingict/logsafe.py, ml/codingict/graph.py, ml/tests/test_logsafe.py"},
    {"id": "T02", "threat": "Unauthenticated or unapproved person calls the API or opens the workbench",
     "surface": "web routes, FastAPI endpoints", "mitigation": "Auth.js sign-in with admin approval, Next proxy, "
     "BACKEND_TOKEN between web and API, per-path role permissions and admin guards",
     "status": "implemented_with_limits", "evidence": "web/proxy.ts, ml/codingict/users.py, ml/codingict/api.py"},
    {"id": "T03", "threat": "One tenant reads another tenant's encounters, users or claims",
     "surface": "database queries and API requests", "mitigation": "tenant derived from the signed-in email header, "
     "tenant-scoped rows, PostgreSQL row-level security helper in db.py",
     "status": "implemented_with_limits", "evidence": "ml/codingict/tenant.py, ml/codingict/db.py; SQLite has no RLS"},
    {"id": "T04", "threat": "Malicious or wrongly typed upload is stored or processed",
     "surface": "POST /intake/document, POST /ingest/document", "mitigation": "content sniffing, type allow-list, "
     "size cap, EICAR/clamd malware-scan hook, rejected files stored nowhere, originals write-once and read-only",
     "status": "implemented_with_limits", "evidence": "ml/codingict/ingest/secure.py; clamd hook is optional"},
    {"id": "T05", "threat": "Licensed code data (CPT, SNOMED, RxNorm, NCCI, WHO ICD-10) is committed",
     "surface": "git history and working tree", "mitigation": "licensed directories are gitignored; only public-domain "
     "ICD-10-CM and synthetic demo data are tracked; fetchers write to the ignored directories",
     "status": "implemented", "evidence": ".gitignore, data/reference/README, scripts/fetch_ncci.py"},
    {"id": "T06", "threat": "Secrets (client secrets, API keys, signing keys) are committed",
     "surface": "repository and container images", "mitigation": "secrets come from environment or host secret "
     "stores; web/.env* and backups/ are gitignored; render.yaml sync: false",
     "status": "implemented", "evidence": ".gitignore, render.yaml, infra/k8s/base/secret.example.yaml"},
    {"id": "T07", "threat": "PHI leaves the deployment to an external LLM provider",
     "surface": "llm.py, ingest/llm_ocr.py", "mitigation": "LLM review and LLM OCR are off by default; offsite "
     "providers require explicit provider configuration and OCR offsite requires its own permission flag",
     "status": "implemented", "evidence": "ml/codingict/llm.py, ml/codingict/ingest/llm_ocr.py"},
    {"id": "T08", "threat": "State is lost on host failure or migration",
     "surface": "artifacts disk and database", "mitigation": "state_backup.sh/state_restore.sh with sha256 check, "
     "age encryption (BACKUP_ENCRYPT=required refuses plaintext), a database export the application's own login can "
     "take under row-level security, checked against the database's own row counts (pg_dump for a login that is not "
     "bound), and a confirmation gate; backup_restore_drill.sh exercises the artifact and database paths",
     "status": "implemented_with_limits", "evidence": "scripts/state_backup.sh, scripts/state_restore.sh, "
     "ml/codingict/backup.py, ml/tests/test_backup.py; not scheduled and no off-platform store chosen; a table of "
     "more than 16 million rows cannot be counted exactly and needs pg_dump with an unbound role"},
    {"id": "T09", "threat": "PHI is kept longer than the retention policy allows",
     "surface": "originals/, jobs/, e2e/, datasets/ under the artifacts directory", "mitigation": "retention "
     "schedule with dry-run plan and confirm-gated purge; operational sweep is scheduled by the operator",
     "status": "implemented_with_limits", "evidence": "retention_policy(), plan_purge(), purge_expired()"},
    {"id": "T10", "threat": "Published coding rules or model artifacts are altered without review",
     "surface": "rule files, model directories, audit provenance", "mitigation": "rule registry draft/review/approve/"
     "publish lifecycle with immutable published versions, hashes in provenance, optional model artifact signing",
     "status": "implemented_with_limits", "evidence": "ml/codingict/policies/registry.py, ml/codingict/models/artifacts.py"},
)

DATA_FLOWS = (
    {"id": "F01", "name": "Browser to web tier", "source": "browser", "destination": "Next.js app",
     "data": "sign-in session, UI requests", "phi": False, "transport": "HTTPS",
     "storage": "session cookie", "controls": "Auth.js session, approval check in proxy.ts"},
    {"id": "F02", "name": "Web tier to API", "source": "Next.js proxy", "destination": "FastAPI API",
     "data": "API request body, user email header, backend token", "phi": True, "transport": "HTTPS on private "
     "network in hosted deployments", "storage": "none", "controls": "BACKEND_TOKEN, x-user-email, tenant header, "
     "role permissions"},
    {"id": "F03", "name": "Document upload", "source": "browser", "destination": "API ingest and intake endpoints",
     "data": "PDF/DOCX/image/TXT documents, sometimes clinical notes", "phi": True, "transport": "HTTPS",
     "storage": "artifacts/originals/<aa>/<sha256> (read-only); intake_cases (PostgreSQL) or artifacts/cases.sqlite",
     "controls": "size/type checks, malware-scan hook, write-once originals"},
    {"id": "F04", "name": "Encounter coding and review", "source": "API Workspace", "destination": "LangGraph and model runtime",
     "data": "note text, concepts, codes, evidence spans, coder decisions", "phi": True, "transport": "in-process",
     "storage": "encounters/events tables and checkpoints (PostgreSQL or workflow.sqlite), feedback.jsonl, audit log",
     "controls": "logsafe redaction, append-only audit events, role checks"},
    {"id": "F05", "name": "TPA claim handling", "source": "API TPA endpoints", "destination": "claim store",
     "data": "patient identifiers, admission data, claim amounts, documents", "phi": True, "transport": "in-process",
     "storage": "tpa_claims, tpa_events, tpa_outbox, tpa_alerts_sent (PostgreSQL) or artifacts/tpa.sqlite, artifacts/alerts.sqlite",
     "controls": "API auth and roles; TPA wiring of "
     "organisation identity is an open owner-A item"},
    {"id": "F06", "name": "Claim export and outbox", "source": "API outbox endpoints", "destination": "billing "
     "endpoint/webhook or export caller", "data": "claim payload, X12/FHIR export", "phi": True,
     "transport": "HTTPS or file response", "storage": "billing_outbox (PostgreSQL) or artifacts/outbox.sqlite",
     "controls": "OUTBOX_SIGNING_SECRET request signing, dry-run output by default"},
    {"id": "F07", "name": "Optional external LLM", "source": "API or ingest OCR", "destination": "configured LLM provider",
     "data": "note text or page text when explicitly enabled", "phi": True, "transport": "HTTPS",
     "storage": "provider-side retention per contract", "controls": "off by default; explicit provider and offsite "
     "opt-in settings; local Ollama option"},
    {"id": "F08", "name": "Email alerts", "source": "TPA alerts", "destination": "SMTP server", "data": "limit "
     "and document reminders", "phi": True, "transport": "SMTP", "storage": "mailboxes",
     "controls": "configured by ALERT_FROM/ALERT_TO/SMTP_*; sent once; operator SMTP account choice"},
    {"id": "F09", "name": "State backup", "source": "artifacts disk and PostgreSQL", "destination": "backup directory",
     "data": "flows, jobs, SQLite files, PostgreSQL dump including PHI and emails", "phi": True, "transport": "local "
     "files", "storage": "backups/ (gitignored, operator custody)", "controls": "sha256 manifest, confirmation gate on "
     "database restore; backups are not encrypted by the script"},
    {"id": "F10", "name": "Sign-in identity provider", "source": "browser", "destination": "Google or Microsoft Entra",
     "data": "authentication claims (no clinical data)", "phi": False, "transport": "HTTPS", "storage": "provider",
     "controls": "OAuth/OIDC via Auth.js; Microsoft domain auto-approval disabled"},
    {"id": "F11", "name": "Documents from another system", "source": "a hospital system, EHR or interface engine",
     "destination": "web /inbound/documents, then API /inbound/documents",
     "data": "one HL7 v2, FHIR R4 or C-CDA document: a clinical note with its date of service and payer", "phi": True,
     "transport": "HTTPS, then the private network",
     "storage": "the note with its encounter (as F04); integration_keys and inbound_messages (PostgreSQL) or "
                "artifacts/integrations.sqlite hold key hashes and, per message, size, SHA-256, format and outcome, "
                "never the text",
     "controls": "a key per sending system, shown once and kept as a SHA-256; the key opens this one path and no "
                 "other, names its workspace, and is revoked at once; 2 MB limit; 60 messages a minute per key; the "
                 "same bytes are coded once; the web route passes on nothing else from the caller"},
    {"id": "F12", "name": "Scans and files from another system", "source": "a hospital system or document store",
     "destination": "web /inbound/files, then API /inbound/files",
     "data": "one PDF, image, Word or text file: a bill, discharge summary, report or identity document, with its "
             "file name", "phi": True, "transport": "HTTPS, then the private network",
     "storage": "the file, its reading and its case, as an upload on the Cases page (F03); inbound_messages holds, "
                "per file, size, SHA-256, kind, the file's name, the cases it went to and the outcome, never the "
                "text",
     "controls": "the same key as F11 and the same pace limit, counted together; the intake checks of F03 (type from "
                 "the content, name against content, page limit, malware-scan hook); 12 MB limit; the same bytes "
                 "are filed once; an erased document is refused; the reply carries no text and no patient name; the "
                 "web route passes on only the file and its name"},
    {"id": "F13", "name": "What became of a message, read back by the system that sent it",
     "source": "API /inbound/messages, through web /inbound/messages", "destination": "the sending system (F11, F12)",
     "data": "for each message that system sent: its record (size, SHA-256, kind, the sender's own reference, "
             "outcome), the encounter's present status and, once the claim is final, its ICD-10 and E/M codes; no "
             "note text, no patient name, no reviewer's words", "phi": True, "transport": "HTTPS",
     "storage": "nothing new is stored; read from inbound_messages and the encounter",
     "controls": "the key the message was sent with, and that key's own messages only (another key's id answers as "
                 "an unknown one); the same pace limit as sending, counted together; a revoked key reads nothing; "
                 "why a message failed is not told; giving a system an encounter's final codes is written to the "
                 "read-access log"},
)

_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("abha", re.compile(r"\b\d{2}-\d{4}-\d{4}-\d{4}\b")),
    ("abha", re.compile(r"\b\d{14}\b")),
    ("aadhaar", re.compile(r"\b\d{4}[\s-]?\d{4}[\s-]?\d{4}\b")),
    ("ssn", re.compile(r"\b\d{3}-\d{2}-\d{4}\b")),
    ("pan", re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b")),
    ("email", re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")),
    ("phone", re.compile(r"(?<!\d)(?:\+?91[-\s]?)?[6-9]\d{9}(?!\d)")),
    ("phone", re.compile(r"(?<!\d)(?:\+?1[-\s]?)?\(?\d{3}\)?[-\s.]\d{3}[-\s.]\d{4}(?!\d)")),
)


class PrivacyError(ValueError):
    pass


def threat_model() -> list[dict]:
    return [dict(item) for item in THREAT_MODEL]


def data_flows() -> list[dict]:
    return [dict(item) for item in DATA_FLOWS]


def retention_policy(days: dict[str, int] | None = None) -> list[dict]:
    chosen = dict(DEFAULT_RETENTION_DAYS)
    for key, value in (days or {}).items():
        if key not in chosen:
            raise PrivacyError(f"unknown retention category: {key}")
        if not isinstance(value, int) or value < 0:
            raise PrivacyError(f"retention days for {key} must be a non-negative integer")
        chosen[key] = value
    return [{"category": key, "directory": key, "days": chosen[key], "description": _RETENTION_DESC[key],
             "auto_purge": True} for key in DEFAULT_RETENTION_DAYS]


def _protected_parts(protected: tuple[str, ...] | list[str]) -> list[str]:
    parts: list[str] = []

    def add(part: str) -> None:
        part = part.strip()
        if len(part) >= 8 and part not in parts:
            parts.append(part)

    for text in protected:
        if not text:
            continue
        add(text)
        for line in text.splitlines():
            add(line)
            for clause in re.split(r"(?<=[:.;])\s+", line):
                add(clause)
    return parts


def _scan_line(line: str, subjects: list[str], file: str | None = None) -> list[dict]:
    findings: list[dict] = []
    seen: set[tuple[int, str]] = set()

    def add(kind: str, column: int) -> None:
        key = (column, kind)
        if key in seen:
            return
        seen.add(key)
        finding = {"kind": kind, "line": None, "column": column}
        if file is not None:
            finding["file"] = file
        findings.append(finding)

    for kind, pattern in _PATTERNS:
        for match in pattern.finditer(line):
            add(kind, match.start() + 1)
    for subject in subjects:
        start = 0
        while True:
            at = line.find(subject, start)
            if at < 0:
                break
            add("protected", at + 1)
            start = at + max(1, len(subject))
    return findings


def scan_text(text: str, protected: tuple[str, ...] | list[str] = ()) -> dict:
    """Check log-style text for direct identifiers and protected note strings. Matches are not echoed."""
    subjects = _protected_parts(protected)
    lines = text.splitlines()
    findings: list[dict] = []
    for number, line in enumerate(lines, 1):
        for finding in _scan_line(line, subjects):
            finding["line"] = number
            findings.append(finding)
    findings.sort(key=lambda f: (f["line"], f["column"], f["kind"]))
    return {"clean": not findings, "lines": len(lines), "findings": findings}


def audit_logs(paths, protected: tuple[str, ...] | list[str] = ()) -> dict:
    """Scan log files (or directories of log files). Runs in-process so nothing is sent anywhere."""
    files: list[Path] = []
    for raw in paths:
        path = Path(raw)
        if path.is_dir():
            files.extend(sorted(p for p in path.rglob("*") if p.is_file() and not p.is_symlink()))
        elif path.is_file():
            files.append(path)
        else:
            raise FileNotFoundError(str(path))
    subjects = _protected_parts(protected)
    findings: list[dict] = []
    for path in files:
        text = path.read_text(encoding="utf-8", errors="replace")
        for number, line in enumerate(text.splitlines(), 1):
            for finding in _scan_line(line, subjects, str(path)):
                finding["line"] = number
                findings.append(finding)
    findings.sort(key=lambda f: (f.get("file", ""), f["line"], f["column"], f["kind"]))
    return {"clean": not findings, "files_checked": len(files), "findings": findings}


def logsafe_self_check(note: str) -> dict:
    """Confirm the redactor removes a protected note before text reaches an output string."""
    from . import logsafe
    with logsafe.protect(note):
        redacted = logsafe.redact(f"processed note: {note}")
    scan = scan_text(redacted, protected=(note,))
    return {"clean": scan["clean"], "redacted": redacted, "findings": scan["findings"]}


def _now_seconds(now: datetime | float | None) -> float:
    if now is None:
        return time.time()
    if isinstance(now, (int, float)):
        return float(now)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    return now.timestamp()


def _iso(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, tz=timezone.utc).isoformat().replace("+00:00", "Z")


def _category_root(root: Path, category: str) -> Path:
    return Path(root) / category


def _managed_files(root: Path, category: str):
    base = _category_root(root, category)
    if not base.is_dir() or base.is_symlink():
        return
    resolved_base = base.resolve()
    for current, dirs, files in os.walk(base, followlinks=False):
        dirs[:] = [d for d in dirs if not (Path(current) / d).is_symlink()]
        for name in files:
            path = Path(current) / name
            if path.is_symlink() or not path.is_file():
                continue
            try:
                path.resolve().relative_to(resolved_base)
            except ValueError:
                continue
            yield path


def plan_purge(root, now: datetime | float | None = None, days: dict[str, int] | None = None,
               categories: list[str] | None = None) -> dict:
    """List managed files older than their retention window. Changes nothing on disk."""
    root = Path(root)
    policy = {item["category"]: item["days"] for item in retention_policy(days)}
    selected = list(DEFAULT_RETENTION_DAYS) if categories is None else list(categories)
    for category in selected:
        if category not in policy:
            raise PrivacyError(f"unknown retention category: {category}")
    cutoff_now = _now_seconds(now)
    items: list[dict] = []
    kept = 0
    for category in selected:
        cutoff = cutoff_now - policy[category] * 86400
        for path in sorted(_managed_files(root, category)):
            stat = path.stat()
            relative = path.relative_to(root).as_posix()
            if stat.st_mtime <= cutoff:
                items.append({"category": category, "path": relative, "bytes": stat.st_size,
                              "modified_at": _iso(stat.st_mtime)})
            else:
                kept += 1
    items.sort(key=lambda item: (item["category"], item["path"]))
    return {"root": str(root), "as_of": _iso(cutoff_now), "policy": policy, "categories": selected,
            "expired": items, "expired_bytes": sum(item["bytes"] for item in items), "kept": kept,
            "total_expired": len(items)}


def purge_expired(root, *, now: datetime | float | None = None, days: dict[str, int] | None = None,
                  categories: list[str] | None = None, confirm: bool = False) -> dict:
    """Delete files found by plan_purge, only inside the managed directories and only with confirm=True."""
    root = Path(root)
    plan = plan_purge(root, now=now, days=days, categories=categories)
    selected = set(plan["categories"])
    deleted: list[dict] = []
    if not confirm:
        return {**plan, "dry_run": True, "deleted": [], "freed_bytes": 0}
    for item in plan["expired"]:
        category = item["category"]
        if category not in selected:
            continue
        target = root / item["path"]
        if target.is_symlink() or not target.is_file():
            continue
        try:
            target.resolve().relative_to(_category_root(root, category).resolve())
        except ValueError:
            continue
        target.unlink()
        deleted.append(item)
    for category in selected:
        base = _category_root(root, category)
        if base.is_dir() and not base.is_symlink():
            for current, _dirs, _files in os.walk(base, topdown=False, followlinks=False):
                path = Path(current)
                if path != base and path.is_dir() and not any(path.iterdir()):
                    path.rmdir()
    return {"root": plan["root"], "as_of": plan["as_of"], "policy": plan["policy"], "categories": plan["categories"],
            "expired": plan["expired"], "expired_bytes": plan["expired_bytes"], "kept": plan["kept"],
            "total_expired": plan["total_expired"], "dry_run": False, "deleted": deleted,
            "freed_bytes": sum(item["bytes"] for item in deleted)}


def delete_original(root, sha256: str) -> bool:
    """Remove one write-once upload original by its sha256. Returns False when it is already gone."""
    if not re.fullmatch(r"[0-9a-f]{64}", sha256 or ""):
        raise PrivacyError("sha256 must be 64 lowercase hex characters")
    path = Path(root) / "originals" / sha256[:2] / sha256
    if path.is_symlink() or not path.is_file():
        return False
    path.unlink()
    parent = path.parent
    if parent.is_dir() and not any(parent.iterdir()):
        parent.rmdir()
    return True


def build_security_report() -> dict:
    return {
        "version": 1,
        "threat_model": threat_model(),
        "data_flows": data_flows(),
        "retention": {"auto_purge": retention_policy(), "retained_state": [dict(item) for item in STATE_STORES]},
        "logging": {"redaction": "ml/codingict/logsafe.py (protect + RedactingFilter + install)",
                    "scan_patterns": [{"kind": kind, "pattern": pattern.pattern} for kind, pattern in _PATTERNS]},
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m codingict.privacy",
                                     description="Security and privacy pack checks.")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("report", help="print the threat model, data flows and retention schedule as JSON")
    scan = sub.add_parser("scan-logs", help="scan log files for direct identifiers and protected note text")
    scan.add_argument("paths", nargs="+")
    scan.add_argument("--protected-file", action="append", default=[],
                      help="file whose text must not appear in the logs (repeatable)")
    purge = sub.add_parser("purge", help="delete expired files in managed artifact directories")
    purge.add_argument("root")
    purge.add_argument("--category", action="append", choices=list(DEFAULT_RETENTION_DAYS), default=[])
    purge.add_argument("--confirm", action="store_true", help="actually delete; without it this is a dry run")
    args = parser.parse_args(argv)

    if args.command == "report":
        print(json.dumps(build_security_report(), indent=2, sort_keys=True))
        return 0
    if args.command == "scan-logs":
        protected = [Path(name).read_text(encoding="utf-8", errors="replace") for name in args.protected_file]
        report = audit_logs(args.paths, protected=protected)
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0 if report["clean"] else 1
    if args.command == "purge":
        report = purge_expired(args.root, categories=args.category or None, confirm=args.confirm)
        print(json.dumps(report, indent=2, sort_keys=True))
        return 0
    return 2


if __name__ == "__main__":
    sys.exit(main())
