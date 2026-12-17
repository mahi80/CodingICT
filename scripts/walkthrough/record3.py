"""Records the showcase walkthrough (v3) from a PRODUCTION build: showcase page, evidence, a coder correction,
a provider query answered, an end-to-end run with a bill estimate, a scanned bill read by OCR, and the STP report.

Needs: backend on :8000 with a throw-away CODINGICT_ARTIFACTS copy, POST /showcase/reset already run (ids in
/tmp/film3/ids.json), the STP job finished, `next start -p 3100` with AUTH_DISABLED=1, Chrome.
Writes /tmp/film3/raw/*.webm and /tmp/film3/marks.json (scene start times for captions and voice).
"""
import json
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = "http://localhost:3100"
ROOT = Path(__file__).resolve().parents[2]
CURSOR = (Path(__file__).parent / "cursor.js").read_text()
IDS = json.loads(Path("/tmp/film3/ids.json").read_text())
marks, T0, pos = [], [0.0], [640, 360]


def mark(n):
    marks.append((n, round(time.time() - T0[0], 1))); print("MARK", n, marks[-1][1], flush=True)


def move(pg, x, y, ms=650):
    n = max(8, int(ms / 16)); x0, y0 = pos
    for i in range(1, n + 1):
        t = i / n; t = t * t * (3 - 2 * t); pg.mouse.move(x0 + (x - x0) * t, y0 + (y - y0) * t); pg.wait_for_timeout(16)
    pos[0], pos[1] = x, y


def click(pg, loc, ms=650, after=400):
    loc.scroll_into_view_if_needed(); b = loc.bounding_box()
    x, y = b["x"] + b["width"] / 2, b["y"] + b["height"] / 2
    move(pg, x, y, ms); pg.wait_for_timeout(120); pg.mouse.click(x, y); pg.wait_for_timeout(after)


def scroll(pg, dy, steps=40):
    for _ in range(steps):
        pg.mouse.wheel(0, dy / steps); pg.wait_for_timeout(16)


with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox", "--force-device-scale-factor=1"])
    w = b.new_page(viewport={"width": 1280, "height": 720})
    for u in ["/showcase", "/queue", "/run", "/metrics"]:
        w.goto(BASE + u); w.wait_for_timeout(2500)
    w.close()
    ctx = b.new_context(viewport={"width": 1280, "height": 720}, record_video_dir="/tmp/film3/raw",
                        record_video_size={"width": 1280, "height": 720})
    ctx.add_init_script(CURSOR)
    pg = ctx.new_page(); T0[0] = time.time()
    pg.goto(BASE + "/showcase"); pg.wait_for_selector("text=Straight-through coding"); pg.wait_for_timeout(600)
    mark("showcase")
    move(pg, 640, 300, 800); pg.wait_for_timeout(2200); scroll(pg, 380, 50); pg.wait_for_timeout(2200)

    mark("evidence")
    pg.goto(f"{BASE}/queue?id={IDS['auto-endocrine']}"); pg.wait_for_timeout(2600)
    cards = pg.locator(".code-card")
    if cards.count():
        click(pg, cards.nth(0), 800, 1800)
        if cards.count() > 2:
            click(pg, cards.nth(2), 700, 1800)
    scroll(pg, 300, 40); pg.wait_for_timeout(1500)

    mark("coder")
    pg.goto(f"{BASE}/queue?id={IDS['coder-catches']}"); pg.wait_for_timeout(2600)
    chip = pg.locator("a:has-text('×')").filter(has=pg.locator("xpath=..")).locator("xpath=..").filter(has_text="R09.02").locator("a:has-text('×')")
    if chip.count():
        click(pg, chip.first, 800, 900)
    reason = pg.locator("label.field:has-text('Reason') select")
    if reason.count():
        click(pg, reason.first, 600, 200); pg.keyboard.press("Escape")
        reason.first.select_option(index=1); pg.wait_for_timeout(700)
    btn = pg.get_by_role("button", name="Submit corrections")
    if btn.count() and btn.is_enabled():
        click(pg, btn, 700, 2600)
    else:
        pg.wait_for_timeout(1500)

    mark("query")
    pg.goto(f"{BASE}/queue?id={IDS['documentation-query']}"); pg.wait_for_timeout(2600)
    ta = pg.locator("[aria-label='Provider query'] textarea")
    if ta.count():
        click(pg, ta.first, 800, 200)
        pg.keyboard.type("Right knee osteoarthritis, primary, unilateral.", delay=35); pg.wait_for_timeout(500)
        click(pg, pg.get_by_role("button", name="Add reply and code again"), 700, 3200)
    else:
        pg.wait_for_timeout(2500)

    mark("run")
    pg.goto(BASE + "/run"); pg.wait_for_timeout(1500)
    sel = pg.locator("select[aria-label='Load a sample note']")
    click(pg, sel, 700, 200); pg.keyboard.press("Escape"); sel.select_option(index=2); pg.wait_for_timeout(700)
    click(pg, pg.get_by_role("button", name="Use a synthetic bill"), 700, 500)
    pol = pg.locator("select[aria-label='Policy']"); pol.select_option(index=1); pg.wait_for_timeout(500)
    click(pg, pg.get_by_role("button", name="Run end to end"), 700, 3500)
    scroll(pg, 700, 60); pg.wait_for_timeout(3000)

    mark("scan")
    scroll(pg, -900, 40); pg.wait_for_timeout(400)
    files = pg.locator("input[type=file]")
    click(pg, files.nth(1), 800, 300)
    files.nth(1).set_input_files(str(ROOT / "data/demo/showcase/scanned_bill.png")); pg.wait_for_timeout(4000)
    scroll(pg, 300, 30); pg.wait_for_timeout(2500)

    mark("stp")
    pg.goto(BASE + "/metrics"); pg.wait_for_timeout(2500)
    stp = pg.locator("text=Straight-through processing by risk tier")
    if stp.count():
        stp.first.scroll_into_view_if_needed(); pg.wait_for_timeout(300); scroll(pg, -120, 10)
    pg.wait_for_timeout(4500)
    mark("end")
    pg.wait_for_timeout(1000)
    ctx.close(); b.close()
json.dump(marks, open("/tmp/film3/marks.json", "w"))
