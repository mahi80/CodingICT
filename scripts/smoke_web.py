"""Browser smoke test for the landing page, workbench and flow builder.

Runs against a signed-out web server (landing page + redirects) and a second server
with AUTH_DISABLED=1 for the authenticated app, both proxying to the FastAPI backend.

  python scripts/smoke_web.py --signed-out-url http://127.0.0.1:3100 \
      --app-url http://127.0.0.1:3101 --out smoke-shots
"""

from __future__ import annotations

import argparse
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

from playwright.sync_api import Page, sync_playwright

DECISION_RE = re.compile(r"Auto-coded|Finalized by coder|Waiting for (?:a )?(?:coder|team lead|physician)")


def wait_for_http(url: str, timeout: float = 120.0) -> None:
    deadline = time.monotonic() + timeout
    last = ""
    while time.monotonic() < deadline:
        try:
            with urllib.request.urlopen(url, timeout=5) as r:
                if r.status == 200:
                    return
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            last = str(e)
        time.sleep(1)
    raise RuntimeError(f"{url} did not become ready in {timeout:.0f}s ({last})")


def wait_ready(urls: list[str], timeout: float = 120.0) -> None:
    for url in urls:
        wait_for_http(url, timeout)


def check(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)


def wait_button_enabled(page: Page, name: str, timeout: int = 60_000) -> None:
    page.wait_for_function(
        """(name) => {
            const b = [...document.querySelectorAll("button")].find((x) => x.textContent.trim().startsWith(name));
            return !!b && !b.disabled;
        }""",
        arg=name,
        timeout=timeout,
    )


def smoke_landing(page: Page, base: str, out: Path) -> None:
    # "/" is protected signed out: the proxy sends us to the landing page.
    page.goto(f"{base}/", wait_until="domcontentloaded")
    page.wait_for_url("**/welcome**", timeout=30_000)
    page.get_by_role("heading", name="Medical coding you can see inside.").wait_for(timeout=30_000)

    # Two walkthroughs side by side (India, United States). One plays by itself; the other waits.
    videos = page.locator("video")
    videos.first.wait_for(state="visible", timeout=30_000)
    check(videos.count() == 2, f"expected two walkthrough videos, found {videos.count()}")
    page.wait_for_function(
        """() => [...document.querySelectorAll("video")].some((v) => !v.paused && v.currentTime > 0.1)""",
        timeout=30_000,
    )
    states = page.evaluate(
        """() => [...document.querySelectorAll("video")].map((v) => ({ready: v.readyState, width: v.videoWidth,
            paused: v.paused, t: v.currentTime, d: v.duration, src: v.currentSrc}))"""
    )
    playing = [i for i, st in enumerate(states) if not st["paused"]]
    check(len(playing) == 1, f"exactly one video should be playing: {states}")
    video = videos.nth(playing[0])
    state = states[playing[0]]
    check(state["ready"] >= 2 and state["width"] > 0, f"video did not load: {state}")
    check(state["d"] > 1, f"video has no playable duration: {state}")
    t0 = video.evaluate("v => v.currentTime")
    page.wait_for_timeout(700)
    t1 = video.evaluate("v => v.currentTime")
    check(t1 > t0, f"video did not advance while playing ({t0} -> {t1})")

    # Starting the other one hands over: the first stops, so two voices never talk over each other.
    other = videos.nth(1 - playing[0])
    other.evaluate("v => v.play()")
    page.wait_for_function(
        """(i) => { const v = document.querySelectorAll("video"); return !v[1 - i].paused && v[1 - i].currentTime > 0.1 && v[i].paused; }""",
        arg=playing[0], timeout=30_000,
    )
    d = other.evaluate("v => v.duration")
    check(d > 1, f"the second video has no playable duration: {d}")

    for name in ("walkthrough.mp4", "walkthrough-us.mp4"):
        resp = page.request.get(f"{base}/{name}", headers={"Range": "bytes=0-1023"})
        check(resp.status in (200, 206), f"{name} returned HTTP {resp.status}")
        check(resp.headers.get("content-type", "").startswith("video/mp4"), f"{name}: unexpected content-type {resp.headers.get('content-type')}")

    # The door for other systems is reachable without a person signed in, and shut without a key.
    for door in ("/inbound/documents", "/inbound/files"):
        for headers in ({}, {"Authorization": "Bearer not-a-key"}, {"Authorization": "Bearer cik_default_000000000000_" + "0" * 48}):
            resp = page.request.post(f"{base}{door}", data="MSH|^~\\&|SMOKE", headers=headers, max_redirects=0)
            check(resp.status == 401, f"{door} without a valid key returned HTTP {resp.status}")
            check(resp.json() == {"detail": "missing or invalid integration key"}, f"unexpected body: {resp.text()[:200]}")
    for path in ("/inbound/messages", "/inbound/messages/in-0000000000000000"):
        for headers in ({}, {"Authorization": "Bearer cik_default_000000000000_" + "0" * 48}):
            resp = page.request.get(f"{base}{path}", headers=headers, max_redirects=0)
            check(resp.status == 401, f"{path} without a valid key returned HTTP {resp.status}")

    # The gate does not run for /api (web/proxy.ts): the route itself must refuse whoever is not signed in.
    for method, path in (("GET", "/api/encounters"), ("GET", "/api/ingest/cases"), ("POST", "/api/ingest/document"),
                         ("POST", "/api/connections/keys"), ("DELETE", "/api/flows/autonomous-coding")):
        resp = page.request.fetch(f"{base}{path}", method=method, data="x" if method == "POST" else None, max_redirects=0)
        check(resp.status == 401 and resp.json() == {"detail": "sign in required"},
              f"{method} {path} signed out returned HTTP {resp.status} {resp.text()[:120]!r}")
    resp = page.request.get(f"{base}/api/auth/session", max_redirects=0)
    check(resp.status == 200, f"/api/auth/session returned HTTP {resp.status}")

    page.goto(f"{base}/flows", wait_until="domcontentloaded")
    page.wait_for_url("**/welcome**", timeout=30_000)
    check("/welcome" in page.url, f"/flows did not redirect to welcome signed out: {page.url}")

    page.goto(f"{base}/welcome", wait_until="domcontentloaded")
    page.get_by_role("heading", name="Medical coding you can see inside.").wait_for(timeout=30_000)
    page.screenshot(path=str(out / "landing.png"), full_page=True)
    print(f"PASS landing: one of two videos playing at {t1:.2f}s and handing over, the door for other systems is shut "
          "without a key, the API answers 401 to nobody, protected routes redirect to /welcome")


def smoke_workbench(page: Page, base: str, out: Path) -> None:
    page.goto(f"{base}/", wait_until="domcontentloaded")
    page.get_by_role("heading", name="Coding workbench").wait_for(timeout=30_000)
    page.wait_for_function(
        "() => { const t = document.querySelector('textarea'); return !!t && t.value.trim().length > 40; }",
        timeout=30_000,
    )
    wait_button_enabled(page, "Run flow")
    page.get_by_role("button", name="Run flow").click()

    page.get_by_role("heading", name="ICD-10-CM codes").wait_for(timeout=120_000)
    check(page.locator(".code-card").count() >= 1, "workbench result has no ICD-10-CM code cards")
    check(page.get_by_role("heading", name="E/M level").is_visible(), "workbench result has no E/M level section")
    decision = page.locator(".badge").filter(has_text=DECISION_RE).first
    decision.wait_for(timeout=10_000)
    check(page.get_by_text("Path:").is_visible(), "workbench result has no flow path trace")
    page.screenshot(path=str(out / "workbench.png"), full_page=True)
    print(f"PASS workbench: {page.locator('.code-card').count()} code card(s), decision '{decision.inner_text().strip()}'")


def smoke_flow_builder(page: Page, base: str, out: Path) -> None:
    page.goto(f"{base}/flows", wait_until="domcontentloaded")
    page.get_by_role("heading", name="Flow builder").wait_for(timeout=30_000)
    link = page.get_by_role("link", name="Autonomous coding with review")
    link.wait_for(timeout=30_000)
    check(page.locator(".flowcard").count() >= 1, "no flow cards on the flow builder page")
    check(page.locator(".flowcard .badge.good").filter(has_text="Valid").count() >= 1, "seeded flow is not marked Valid")
    link.click()
    page.wait_for_url("**/flows/autonomous-coding", timeout=30_000)

    studio = page.locator(".studio")
    studio.wait_for(timeout=30_000)
    page.wait_for_function(
        """() => { const i = document.querySelector('input[aria-label="Flow name"]'); return !!i && i.value.length > 0; }""",
        timeout=30_000,
    )
    page.locator(".fnode").first.wait_for(timeout=30_000)
    nodes = page.locator(".fnode").count()
    check(nodes >= 5, f"flow canvas rendered only {nodes} step(s)")
    check(studio.locator(".studio-top .badge.good").filter(has_text="Valid").count() >= 1, "flow header does not show Valid")

    # The details panel starts hidden to give the canvas room.
    page.locator('button[title="Show or hide the details panel"]').click()
    page.get_by_role("tab", name="Test run").click()
    page.wait_for_function(
        """() => { const t = document.querySelector('textarea[aria-label="Note to run"]'); return !!t && t.value.trim().length > 40; }""",
        timeout=30_000,
    )
    wait_button_enabled(page, "Run on the canvas")
    page.get_by_role("button", name="Run on the canvas").click()
    page.get_by_text("The steps this note went through are highlighted on the canvas.").wait_for(timeout=120_000)
    check(page.locator(".fnode .lamp").count() >= 1, "test run did not light any step status lamps")
    check(page.locator(".react-flow__edge.ran").count() >= 1, "test run did not highlight any edges")
    decision = studio.locator(".badge").filter(has_text=DECISION_RE).first
    decision.wait_for(timeout=10_000)
    page.screenshot(path=str(out / "flow-builder.png"), full_page=True)
    print(f"PASS flow builder: {nodes} steps on the canvas, test run decision '{decision.inner_text().strip()}'")


def main() -> int:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    ap.add_argument("--signed-out-url", default="http://127.0.0.1:3100")
    ap.add_argument("--app-url", default="http://127.0.0.1:3101")
    ap.add_argument("--out", default="smoke-shots")
    ap.add_argument("--wait-timeout", type=float, default=120.0)
    args = ap.parse_args()

    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    signed_out = args.signed_out_url.rstrip("/")
    app_url = args.app_url.rstrip("/")

    wait_ready([f"{app_url}/api/samples", f"{signed_out}/welcome"], timeout=args.wait_timeout)

    with sync_playwright() as p:
        browser = p.chromium.launch()
        context = browser.new_context(viewport={"width": 1440, "height": 1000})
        page = context.new_page()
        page.set_default_timeout(45_000)
        page_errors: list[tuple[str, str]] = []
        page.on("pageerror", lambda e: page_errors.append((page.url, str(e))))
        try:
            smoke_landing(page, signed_out, out)
            smoke_workbench(page, app_url, out)
            smoke_flow_builder(page, app_url, out)
            check(not page_errors, f"uncaught page errors: {page_errors}")
        except Exception as e:
            shot = out / "failure.png"
            try:
                page.screenshot(path=str(shot), full_page=True)
            except Exception:
                pass
            print(f"FAIL {type(e).__name__}: {e}", file=sys.stderr)
            print(f"screenshot: {shot}", file=sys.stderr)
            return 1
        finally:
            context.close()
            browser.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
