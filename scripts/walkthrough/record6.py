"""How-to walkthrough (v6), filmed from a PRODUCTION build with the market set to India, as the live demo is.

Scenes: 1 build a flow and test it on the canvas, 2 run a note (codes with their evidence, the path it took),
3 review (the claim the AI second opinion sent to a coder), Cases (documents filed with the right patient),
Bill and policy (the estimate and how it was worked out), Cashless claims (IRDAI limits, eligibility, payment),
Checks (blind QA sample, Intelligence Assurance), 4-5 measure and improve (risk tiers, releases, customer setup).

What it is filmed against (see seed6.py and replay_llm.py beside this file):
- the backend on :8000 with a throw-away CODINGICT_ARTIFACTS, seeded by seed6.py: the same coding flow the live demo
  has, the showcase, three more synthetic notes, example customer-setup records; nothing but synthetic data;
- the AI second opinion answered by replay_llm.py, which returns only what the live deployment's AI answered for the
  same synthetic note and the same proposed codes, and refuses everything else;
- `next build && next start -p 3100` with AUTH_DISABLED=1.

Each scene lasts at least as long as its narration (durations.json from the voice step). Writes <out>/raw/*.webm and
<out>/marks.json: [[scene, start, end], ...] in seconds from the start of the recording. The time between one scene's
end and the next one's start (a page loading) is left out of the film.

    python3 scripts/walkthrough/record6.py /tmp/film6 /tmp/film6/voice/durations.json
"""
import json
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

OUT = Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/film6")
VOICE = json.loads(Path(sys.argv[2]).read_text()) if len(sys.argv) > 2 else {}
BASE = "http://localhost:3100"
ROOT = Path(__file__).resolve().parents[2]
CURSOR = (Path(__file__).parent / "cursor.js").read_text()
SAMPLE = "enc-11575"                      # the showcase's straight-through note (synthetic)
marks, T0, pos = [], [0.0], [640, 360]


def now():
    return round(time.time() - T0[0], 2)


def scene(name):
    marks.append([name, now(), None])
    print("SCENE", name, marks[-1][1], flush=True)


def cut(pg, name):
    """End the scene, but not before its narration has had time to finish."""
    assert marks[-1][0] == name and marks[-1][2] is None
    need = VOICE.get(name, 0) + 0.9
    left = need - (now() - marks[-1][1])
    if left > 0:
        pg.wait_for_timeout(int(left * 1000))
    marks[-1][2] = now()
    print("  CUT", name, marks[-1][2], "length", round(marks[-1][2] - marks[-1][1], 1), flush=True)


def move(pg, x, y, ms=650):
    n = max(8, int(ms / 16)); x0, y0 = pos
    for i in range(1, n + 1):
        t = i / n; t = t * t * (3 - 2 * t); pg.mouse.move(x0 + (x - x0) * t, y0 + (y - y0) * t); pg.wait_for_timeout(16)
    pos[0], pos[1] = x, y


def click(pg, loc, ms=650, after=400):
    loc.scroll_into_view_if_needed(); b = loc.bounding_box()
    x, y = b["x"] + b["width"] / 2, b["y"] + b["height"] / 2
    move(pg, x, y, ms); pg.wait_for_timeout(120); pg.mouse.click(x, y); pg.wait_for_timeout(after)


def hover(pg, loc, ms=600, after=0):
    """Point at something if it is there; a missing detail never stops the take."""
    try:
        if not loc.count():
            print("  (not on the page, skipped)", flush=True)
            return False
        b = loc.first.bounding_box()
        if not b:
            return False
        move(pg, min(1260, b["x"] + min(b["width"] / 2, 220)), b["y"] + b["height"] / 2, ms)
        pg.wait_for_timeout(after)
        return True
    except Exception as e:  # noqa: BLE001
        print("  (hover skipped:", type(e).__name__, ")", flush=True)
        return False


def scroll(pg, dy, steps=None):
    steps = steps or max(14, int(abs(dy) / 14))
    for _ in range(steps):
        pg.mouse.wheel(0, dy / steps); pg.wait_for_timeout(16)


def bring(pg, loc, top=190):
    """Scroll smoothly until the element sits `top` pixels below the top of the window."""
    try:
        b = loc.first.bounding_box()
        if b and abs(b["y"] - top) > 12:
            scroll(pg, b["y"] - top)
            pg.wait_for_timeout(250)
    except Exception as e:  # noqa: BLE001
        print("  (scroll skipped:", type(e).__name__, ")", flush=True)


def pick_sample(pg):
    sel = pg.locator("select").filter(has=pg.locator("option", has_text=SAMPLE)).first
    hover(pg, sel, 600, 250)
    sel.select_option(label=next(o for o in sel.locator("option").all_inner_texts() if SAMPLE in o))
    pg.wait_for_timeout(700)


with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/google-chrome",
                          args=["--no-sandbox", "--force-device-scale-factor=1", "--no-proxy-server", "--disable-background-networking",
                                "--disable-sync", "--disable-component-update", "--no-first-run", "--disable-default-apps"])
    w = b.new_page(viewport={"width": 1280, "height": 720})
    for u in ["/flows", "/flows/showcase-coding", "/?flow=showcase-coding", "/queue", "/cases", "/billing", "/tpa", "/qa",
              "/intelligence", "/metrics", "/learning", "/admin/setup"]:        # warm every page; reads only
        w.goto(BASE + u); w.wait_for_timeout(2200)
    w.close()
    (OUT / "raw").mkdir(parents=True, exist_ok=True)
    ctx = b.new_context(viewport={"width": 1280, "height": 720}, record_video_dir=str(OUT / "raw"),
                        record_video_size={"width": 1280, "height": 720})
    ctx.add_init_script(CURSOR)
    pg = ctx.new_page(); T0[0] = time.time()

    # ---- 1 build a flow -------------------------------------------------------------------------------------------
    pg.goto(BASE + "/flows"); pg.wait_for_timeout(1400)
    scene("build")
    hover(pg, pg.locator(".journey li").nth(0), 700, 700)
    opener = pg.locator("main a[href='/flows/showcase-coding']", has_text="Open").first
    bring(pg, opener, top=420)
    click(pg, opener, 800, 2400)
    fit = pg.locator("button[title*='Line the steps up']")
    if fit.count():
        click(pg, fit.first, 600, 900)
    click(pg, pg.get_by_role("button", name="Details", exact=True), 700, 500)
    click(pg, pg.get_by_role("tab", name="Test run"), 600, 400)
    pick_sample(pg)
    click(pg, pg.get_by_role("button", name="Run on the canvas"), 700, 4200)
    hover(pg, pg.locator(".react-flow__node", has_text="LLM secon"), 800, 1300)
    hover(pg, pg.get_by_text("Auto-coded").first, 700, 900)
    cut(pg, "build")

    # ---- 2 run notes ----------------------------------------------------------------------------------------------
    click(pg, pg.get_by_role("link", name="Run in workbench"), 700, 2200)
    scene("run")
    hover(pg, pg.locator(".journey li").nth(1), 600, 300)
    pick_sample(pg)
    click(pg, pg.get_by_role("button", name="Run flow"), 700, 300)
    pg.wait_for_selector(".flow-strip", timeout=60000); pg.wait_for_timeout(900)
    bring(pg, pg.locator(".flow-strip"), top=150)
    hover(pg, pg.locator(".flow-step", has_text="LLM second opinion"), 800, 1100)
    codes = pg.get_by_text("ICD-10-CM codes").last
    bring(pg, codes, top=120)
    for title in ("Type 2 diabetes mellitus with other diabetic kidney complication", "Chronic kidney disease, stage 3a"):
        row = pg.get_by_text(title).first
        if row.count():
            click(pg, row, 700, 1300)
    cut(pg, "run")

    # ---- 3 review -------------------------------------------------------------------------------------------------
    pg.goto(BASE + "/queue"); pg.wait_for_timeout(1500)
    scene("review")
    hover(pg, pg.locator(".journey li").nth(2), 600, 500)
    click(pg, pg.locator("tbody tr", has_text="Cardiology").first, 800, 1600)
    why = pg.locator("ul.reasons li")
    hover(pg, why.nth(0), 800, 1700)
    hover(pg, why.nth(3), 700, 1500)
    click(pg, pg.get_by_role("button", name="Approve as proposed"), 900, 2400)
    cut(pg, "review")

    # ---- cases ----------------------------------------------------------------------------------------------------
    pg.goto(BASE + "/cases"); pg.wait_for_timeout(1300)
    scene("cases")
    hover(pg, pg.get_by_text("Upload documents").first, 700, 400)
    pg.locator("input[type=file]").set_input_files([str(ROOT / "data/demo/showcase/scanned_bill.png"),
                                                    str(ROOT / "ml/tests/fixtures/synthetic_hindi_note.png")])
    for _ in range(40):
        pg.wait_for_timeout(250)
        if pg.locator("tbody tr").count() >= 4:
            break
    pg.wait_for_timeout(600)
    hover(pg, pg.locator("tbody tr", has_text="synthetic_hindi_note").first, 700, 1500)
    hover(pg, pg.locator("tbody tr", has_text="DH-").first, 600, 1300)
    cut(pg, "cases")

    # ---- bill and policy ------------------------------------------------------------------------------------------
    pg.goto(BASE + "/billing"); pg.wait_for_timeout(1300)
    scene("bill")
    click(pg, pg.get_by_role("button", name="Try a synthetic bill"), 700, 2300)
    fill = pg.get_by_role("button", name="Fill with a synthetic policy")
    bring(pg, fill, top=200)
    click(pg, fill, 700, 900)
    work = pg.get_by_role("button", name="Work out the estimate")
    bring(pg, work, top=430)
    click(pg, work, 700, 2300)
    bring(pg, pg.get_by_text("3. Estimate").first, top=110)
    hover(pg, pg.get_by_text("Estimated payable").first, 700, 1400)
    hover(pg, pg.get_by_text("room rent cap").first, 700, 1500)
    hover(pg, pg.get_by_text("proportionate deduction").first, 500, 1300)
    cut(pg, "bill")

    # ---- cashless claims ------------------------------------------------------------------------------------------
    pg.goto(BASE + "/tpa"); pg.wait_for_timeout(1500)
    scene("india")
    hover(pg, pg.get_by_text("Decided within the IRDAI limit").first, 700, 1400)
    row = pg.locator("tr.click").first
    bring(pg, row, top=420)
    click(pg, row, 800, 1500)
    hover(pg, pg.get_by_text("Eligibility.").first, 800, 1500)
    hover(pg, pg.get_by_text("Waiting for the bank").first, 700, 1200)
    hover(pg, pg.get_by_role("button", name="Confirm payment"), 600, 1000)
    bring(pg, pg.get_by_text("Claim file").first, top=170)
    pg.wait_for_timeout(1400)
    bring(pg, pg.get_by_text("History", exact=True).first, top=150)
    pg.wait_for_timeout(1300)
    cut(pg, "india")

    # ---- checks ---------------------------------------------------------------------------------------------------
    pg.goto(BASE + "/qa"); pg.wait_for_timeout(1300)
    scene("checks")
    hover(pg, pg.get_by_text("Intelligence Assurance").first, 600, 1100)
    click(pg, pg.get_by_role("button", name="Draw this week's sample"), 800, 2600)
    hover(pg, pg.locator("tbody tr").first, 600, 900)
    pg.goto(BASE + "/intelligence"); pg.wait_for_timeout(1500)
    hover(pg, pg.get_by_text("Finalized without a person").first, 700, 1100)
    hover(pg, pg.get_by_text("Assurance: serious findings").first, 700, 1400)
    cut(pg, "checks")

    # ---- 4-5 measure and improve ----------------------------------------------------------------------------------
    pg.goto(BASE + "/metrics"); pg.wait_for_timeout(1500)
    scene("improve")
    bring(pg, pg.get_by_text("Straight-through processing by risk tier").first, top=150)
    hover(pg, pg.get_by_text("low risk").first, 600, 1700)
    pg.goto(BASE + "/learning"); pg.wait_for_timeout(1500)
    bring(pg, pg.get_by_text("Releases").first, top=200)
    hover(pg, pg.get_by_text("Releases").first, 500, 1700)
    pg.goto(BASE + "/admin/setup"); pg.wait_for_timeout(1500)
    hover(pg, pg.get_by_text("In force today").first, 600, 900)
    hover(pg, pg.get_by_text("approved:").first, 700, 2000)
    cut(pg, "improve")
    pg.wait_for_timeout(500)
    ctx.close(); b.close()
(OUT / "marks.json").write_text(json.dumps(marks))
print(json.dumps(marks))
