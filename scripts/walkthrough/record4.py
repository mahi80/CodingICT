"""How-to walkthrough (v4): the five steps in order, from a PRODUCTION build.
1 Build a flow (flow builder: open a flow, test run on the canvas, Run in workbench)
2 Run notes (workbench: run a sample, see the path it took)
3 Review (review queue: approve)   4 Measure (STP by risk tier)   5 Improve (learning)
Needs: backend on :8000 (throw-away CODINGICT_ARTIFACTS), STP computed, `next start -p 3100` with AUTH_DISABLED=1.
Writes /tmp/film4/raw/*.webm and /tmp/film4/marks.json.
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
    for u in ["/flows", "/flows/autonomous-coding", "/", "/queue", "/metrics", "/learning"]:
        w.goto(BASE + u); w.wait_for_timeout(2500)
    w.close()
    ctx = b.new_context(viewport={"width": 1280, "height": 720}, record_video_dir="/tmp/film4/raw",
                        record_video_size={"width": 1280, "height": 720})
    ctx.add_init_script(CURSOR)
    pg = ctx.new_page(); T0[0] = time.time()
    pg.goto(BASE + "/flows"); pg.wait_for_timeout(1500)
    mark("build")
    hover(pg, pg.locator(".journey li").nth(0), 800); pg.wait_for_timeout(1500)
    click(pg, pg.locator("main a:has-text('Open')").first, 800, 2200)
    fit = pg.locator("button[title*='Line the steps up']")
    if fit.count():
        click(pg, fit.first, 600, 900)
    click(pg, pg.get_by_role("button", name="Details", exact=True), 700, 600)
    click(pg, pg.get_by_role("tab", name="Test run"), 600, 500)
    click(pg, pg.get_by_role("button", name="Run on the canvas"), 700, 300)
    pg.wait_for_timeout(3500)
    nodes = pg.locator(".react-flow__node")
    if nodes.count() > 5:
        hover(pg, nodes.nth(5), 800)
    pg.wait_for_timeout(1500)
    mark("run")
    click(pg, pg.get_by_role("link", name="Run in workbench"), 800, 2500)
    click(pg, pg.get_by_role("button", name="Run flow"), 800, 3500)
    strip = pg.locator(".flow-strip")
    strip.scroll_into_view_if_needed(); pg.wait_for_timeout(300)
    hover(pg, pg.locator(".flow-step.stop").first if pg.locator(".flow-step.stop").count() else strip, 900)
    pg.wait_for_timeout(2500)
    eid = pg.evaluate("fetch('/api/encounters?status=pending_review&limit=1').then(r => r.json()).then(j => (j.items[0] || {}).encounter_id)")
    mark("review")
    pg.goto(f"{BASE}/queue?id={eid}" if eid else BASE + "/queue"); pg.wait_for_timeout(2600)
    hover(pg, pg.locator(".journey li").nth(2), 700); pg.wait_for_timeout(800)
    appr = pg.get_by_role("button", name="Approve as proposed")
    if appr.count():
        click(pg, appr, 900, 2600)
    mark("measure")
    pg.goto(BASE + "/metrics"); pg.wait_for_timeout(2200)
    stp = pg.locator("text=Straight-through processing by risk tier")
    if stp.count():
        stp.first.scroll_into_view_if_needed(); scroll(pg, -120, 10)
    pg.wait_for_timeout(4000)
    mark("improve")
    pg.goto(BASE + "/learning"); pg.wait_for_timeout(2500); scroll(pg, 300, 40); pg.wait_for_timeout(3000)
    mark("end")
    pg.wait_for_timeout(800)
    ctx.close(); b.close()
json.dump(marks, open("/tmp/film4/marks.json", "w"))
