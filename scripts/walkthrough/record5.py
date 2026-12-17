"""How-to walkthrough (v5): after coding. The showcase claims, a US claim denied and worked, an Indian cashless
claim through to the payment instruction, Cases and QA audit. Needs the backend on :8000 (throw-away
CODINGICT_ARTIFACTS, showcase reset) and `next start -p 3100` with AUTH_DISABLED=1. Writes /tmp/film5/raw/*.webm
and /tmp/film5/marks.json.
"""
import json
import re
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

BASE = "http://localhost:3100"
CURSOR = (Path(__file__).parent / "cursor.js").read_text()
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


def hover(pg, loc, ms=600):
    loc.scroll_into_view_if_needed(); b = loc.bounding_box(); move(pg, b["x"] + b["width"] / 2, b["y"] + b["height"] / 2, ms)


def scroll(pg, dy, steps=40):
    for _ in range(steps):
        pg.mouse.wheel(0, dy / steps); pg.wait_for_timeout(16)


with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox", "--force-device-scale-factor=1"])
    w = b.new_page(viewport={"width": 1280, "height": 720})
    for u in ["/showcase", "/rcm", "/tpa", "/cases", "/qa"]:
        w.goto(BASE + u); w.wait_for_timeout(2500)
    w.close()
    ctx = b.new_context(viewport={"width": 1280, "height": 720}, record_video_dir="/tmp/film5/raw",
                        record_video_size={"width": 1280, "height": 720})
    ctx.add_init_script(CURSOR)
    pg = ctx.new_page(); T0[0] = time.time()
    pg.goto(BASE + "/showcase"); pg.wait_for_timeout(1200)
    mark("showcase")
    pg.wait_for_timeout(1500)
    pg.evaluate("document.evaluate(\"//h2[contains(., 'What happens to the claim')]\", document, null, 9, null).singleNodeValue.parentElement.style.paddingBottom = '320px'")  # room to scroll
    pg.evaluate("document.evaluate(\"//h2[contains(., 'What happens to the claim')]\", document, null, 9, null).singleNodeValue.scrollIntoView({behavior: 'smooth', block: 'start'})")
    pg.wait_for_timeout(900)
    pg.wait_for_timeout(800)
    for i in range(3):
        hover(pg, pg.locator("section:has-text('US claim: coded'), section:has-text('US claim: denied'), section:has-text('India cashless claim')").nth(i), 700)
        pg.wait_for_timeout(1700)
    mark("us")
    pg.goto(BASE + "/rcm"); pg.wait_for_timeout(1800)
    hover(pg, pg.locator("text=Clean claim rate").first, 700); pg.wait_for_timeout(1200)
    click(pg, pg.locator("tr.click:has-text('Denied')").first, 800, 1500)
    hover(pg, pg.locator("td:has-text('CO-50')").first, 800); pg.wait_for_timeout(2000)
    hover(pg, pg.locator("text=Work to do").first, 600); pg.wait_for_timeout(1500)
    click(pg, pg.get_by_role("button", name="Draft appeal"), 800, 2500)
    hover(pg, pg.locator("text=Files:").first, 700); pg.wait_for_timeout(2000)
    mark("india")
    pg.goto(BASE + "/tpa"); pg.wait_for_timeout(1800)
    hover(pg, pg.locator("text=Decided within the IRDAI limit").first, 700); pg.wait_for_timeout(1800)
    click(pg, pg.locator("tr.click").first, 800, 1500)
    hover(pg, pg.locator("text=Eligibility.").first, 800); pg.wait_for_timeout(2000)
    hover(pg, pg.locator("text=Waiting for the bank").first, 700); pg.wait_for_timeout(1500)
    hover(pg, pg.get_by_role("button", name="Confirm payment"), 600); pg.wait_for_timeout(1800)
    hover(pg, pg.locator("text=Claim file").first, 700); pg.wait_for_timeout(1500)
    pg.locator("h3:has-text('History'), strong:has-text('History'), :text-is('History')").first.scroll_into_view_if_needed(); pg.wait_for_timeout(2200)
    mark("cases")
    pg.goto(BASE + "/cases"); pg.wait_for_timeout(1500)
    root = Path(__file__).resolve().parents[2]
    hover(pg, pg.locator("text=Upload documents").first, 700)
    pg.locator("input[type=file]").set_input_files([str(root / "data/demo/showcase/scanned_bill.png"),
                                                    str(root / "ml/tests/fixtures/synthetic_hindi_note.png")])
    pg.wait_for_timeout(9000)
    mark("qa")
    pg.goto(BASE + "/qa"); pg.wait_for_timeout(1500)
    click(pg, pg.get_by_role("button", name="Draw this week's sample"), 800, 4000)
    mark("end")
    pg.wait_for_timeout(800)
    ctx.close(); b.close()
json.dump(marks, open("/tmp/film5/marks.json", "w"))
