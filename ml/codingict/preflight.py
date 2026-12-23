"""Pre-meeting check: run each part of the demo once, without creating encounters, and say green, amber or red.

green = works; amber = works but something a client may ask about is not set up; red = broken, fix before presenting.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _check(name: str, fn) -> dict:
    t0 = time.time()
    try:
        level, detail = fn()
    except Exception as e:  # a failing check is a red line, never a crash of the whole report
        level, detail = "red", f"{type(e).__name__}: {str(e)[:200]}"
    return {"check": name, "level": level, "detail": detail, "ms": round((time.time() - t0) * 1000)}


def run(ws) -> dict:
    from . import demo, e2e
    spec = json.loads(demo.CASES.read_text())
    auto_case = next(c for c in spec["cases"] if c["expect"] == "auto")

    def model():
        ws.pipeline(ws.resolve(None))
        return "green", f"model {ws.resolve(None)} loaded and its signature verified"

    def coding():
        r = ws.pipeline(ws.resolve(None)).code(auto_case["text"])
        codes = [c["code"] for c in r["codes"]]
        ok = r["decision"] == "auto"
        return ("green" if ok else "amber"), f"showcase note coded as {', '.join(codes)} ({r['decision']})"

    def ocr():
        import io
        import shutil
        from PIL import Image, ImageDraw, ImageFont
        if not shutil.which("tesseract"):
            return "amber", "no OCR engine on this server: scans cannot be read, text PDFs and Word still work"
        from .ingest.layout import TesseractEngine
        im = Image.new("L", (900, 120), 255)
        ImageDraw.Draw(im).text((20, 35), "Room Rent (3 days) 13,500.00", fill=0,
                                font=ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", 34))
        b = io.BytesIO(); im.save(b, "PNG")
        lay = TesseractEngine().analyse(b.getvalue(), "check.png")
        ok = "13,500.00" in lay["text"]
        return ("green" if ok else "red"), ("read a test line correctly" if ok else f"misread a test line: {lay['text'][:60]!r}")

    def estimate():
        from .bill import parse_bill
        from .policies import estimate_bill
        bill = parse_bill((ROOT / spec["bill"]["bill_file"]).read_text())
        out = estimate_bill(bill, e2e.load_policy(spec["bill"]["policy_id"]), market="IN",
                            as_of=spec.get("date_of_service") or "2027-01-15")
        return "green", f"demo bill estimate {out['totals']['payable']:,.2f} payable"

    def showcase():
        m = demo.load(ws)
        if not m:
            return "amber", "showcase not prepared yet: press Prepare showcase"
        if not m.get("all_as_expected"):
            return "red", "a showcase case did not come out as the story expects: reset it and look"
        waiting = {c["key"]: c["status"] for c in m["cases"]}
        live = waiting.get("coder-catches") == "pending_review" and waiting.get("documentation-query") == "query_sent"
        return ("green" if live else "amber"), ("ready to present" if live else "cases 3 or 4 were already used: press Reset showcase")

    def billing():
        import os
        if os.environ.get("BILLING_WEBHOOK_URL") and os.environ.get("OUTBOX_SIGNING_SECRET"):
            return "green", "billing endpoint and signing secret are set"
        return "amber", "claims are not sent anywhere (BILLING_WEBHOOK_URL / OUTBOX_SIGNING_SECRET not set); say this is a configured step"

    def vision():
        from .ingest.llm_ocr import config
        c = config()
        return ("green" if c["ready"] else "amber"), (f"{c['provider']} {c['model']}" if c["ready"] else f"vision-model OCR off ({c['why_not']})")

    def llm():
        from .llm import LLMSettings
        s = LLMSettings.from_env()
        if not s.ready:
            return "amber", "no LLM second opinion configured"
        from .deid import enabled
        if s.provider in ("openrouter", "bedrock") and not enabled(s.provider):
            return "amber", f"{s.provider} {s.model}; patient details are NOT held back (CODINGICT_LLM_DEIDENTIFY=off)"
        held = "; names, IDs, dates and contacts held back" if enabled(s.provider) else ""
        return "green", f"{s.provider} {s.model}{held}"

    def market():
        from . import market as mk
        m = mk.get(ws.root)
        if m["market"] == "ALL":
            return "amber", "no market chosen: US and India screens both show"
        gaps = [r["item"] for r in m["profile"]["readiness"] if r["status"] == "not_built"]
        return ("amber" if gaps else "green"), f"{m['profile']['name']}" + (f"; not built yet: {', '.join(gaps)}" if gaps else "")

    def isolation():
        conn = ws.conn
        if conn.kind != "postgres":
            return "amber", ("SQLite files, one set for each workspace: only the folder keeps tenants apart. "
                             "Row-level security needs PostgreSQL (DATABASE_URL)")
        from .db import rls_report
        r = rls_report(conn.pool, conn.schema)
        if r["open"]:
            return "red", f"tables the database does not keep tenants apart in: {', '.join(r['open'])}"
        return "green", (f"row-level security on {len(r['secured'])} tables; shared on purpose (read before a tenant is known): "
                         f"{', '.join(r['shared']) or 'none'}")

    checks = [_check(n, f) for n, f in [("Market", market), ("Model", model), ("Coding", coding), ("OCR", ocr), ("Bill estimate", estimate),
                                         ("Showcase", showcase), ("Send to billing", billing), ("Vision OCR", vision),
                                         ("LLM second opinion", llm), ("Tenant isolation", isolation)]]
    worst = "red" if any(c["level"] == "red" for c in checks) else "amber" if any(c["level"] == "amber" for c in checks) else "green"
    return {"overall": worst, "checks": checks, "at": time.time()}
