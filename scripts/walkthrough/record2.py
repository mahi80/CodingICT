"""Records the second walkthrough (web/public/walkthrough.mp4 candidate) from a PRODUCTION build (no dev badge).

Needs: backend on :8000 with a throw-away CODINGICT_ARTIFACTS copy and ~20 synthetic notes already run (see seed in the commit
message of this file), `next start -p 3100` with AUTH_DISABLED=1, the STP job already computed, Chrome, ffmpeg, Pillow.
Writes /tmp/film/raw/*.webm and /tmp/film/marks.json (scene start times, used for the captions).
"""
import json, math, time
from playwright.sync_api import sync_playwright

BASE = "http://localhost:3100"
CURSOR = open(__file__.replace("record2.py", "cursor.js")).read()
marks = []; T0 = [0.0]; pos = [640, 360]


def mark(name):
    marks.append((name, round(time.time() - T0[0], 1))); print("MARK", name, marks[-1][1], flush=True)


def ease(t): return t * t * (3 - 2 * t)


def move(pg, x, y, ms=650):
    n = max(8, int(ms / 16)); x0, y0 = pos
    for i in range(1, n + 1):
        t = ease(i / n); pg.mouse.move(x0 + (x - x0) * t, y0 + (y - y0) * t); pg.wait_for_timeout(16)
    pos[0], pos[1] = x, y


def center(loc):
    loc.scroll_into_view_if_needed(); b = loc.bounding_box(); return b["x"] + b["width"] / 2, b["y"] + b["height"] / 2


def click(pg, loc, ms=650, after=350):
    x, y = center(loc); move(pg, x, y, ms); pg.wait_for_timeout(120); pg.mouse.click(x, y); pg.wait_for_timeout(after)


def hover(pg, loc, ms=600):
    x, y = center(loc); move(pg, x, y, ms)


def scroll(pg, dy, steps=40, dt=16):
    for _ in range(steps): pg.mouse.wheel(0, dy / steps); pg.wait_for_timeout(dt)


with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox", "--force-device-scale-factor=1"])
    w = b.new_page(viewport={"width": 1280, "height": 720})
    for u in ["/", "/queue", "/metrics", "/billing"]:
        w.goto(BASE + u); w.wait_for_timeout(2500)
    w.close()
    ctx = b.new_context(viewport={"width": 1280, "height": 720}, record_video_dir="/tmp/film/raw", record_video_size={"width": 1280, "height": 720})
    ctx.add_init_script(CURSOR)
    pg = ctx.new_page(); T0[0] = time.time()
    pg.goto(BASE + "/"); pg.wait_for_timeout(1600)
    mark("note")
    sel = pg.locator("select").nth(1); click(pg, sel, 700, 200); pg.keyboard.press("Escape"); sel.select_option(index=3); pg.wait_for_timeout(1500)
    dos = pg.locator("input[type=date]").first; click(pg, dos, 600, 200); pg.keyboard.type("01152027"); pg.wait_for_timeout(900)
    mark("run")
    click(pg, pg.get_by_role("button", name="Run flow"), 800, 300); pg.wait_for_timeout(3200)
    scroll(pg, 330, 45); pg.wait_for_timeout(1200)
    cards = pg.locator(".code-card")
    if cards.count(): click(pg, cards.first, 700, 2200)
    scroll(pg, 520, 60); pg.wait_for_timeout(2600)
    mark("guidance")
    scroll(pg, 520, 60); pg.wait_for_timeout(2600)
    mark("review")
    click(pg, pg.locator(".side a[href='/queue']"), 900, 1200)
    click(pg, pg.locator("tbody tr").nth(1), 800, 2200)
    scroll(pg, 260, 40); pg.wait_for_timeout(2400)
    mark("stp")
    click(pg, pg.locator(".side a[href='/metrics']"), 900, 1800)
    pg.wait_for_selector("text=Straight-through", timeout=15000) if pg.locator("text=Straight-through").count() else None
    scroll(pg, 260, 40); pg.wait_for_timeout(4500)
    mark("bill")
    click(pg, pg.locator(".side a[href='/billing']"), 900, 1200)
    click(pg, pg.get_by_role("button", name="Try a synthetic bill"), 800, 2600)
    scroll(pg, 520, 50); pg.wait_for_timeout(1500)
    click(pg, pg.get_by_role("button", name="Fill with a synthetic policy"), 800, 900)
    click(pg, pg.get_by_role("button", name="Work out the estimate"), 800, 2500)
    scroll(pg, 600, 60); pg.wait_for_timeout(3200)
    mark("end")
    pg.wait_for_timeout(1200)
    ctx.close(); b.close()
json.dump(marks, open("/tmp/film/marks.json", "w"))
