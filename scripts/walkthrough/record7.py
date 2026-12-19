"""Two how-to walkthroughs (v7), one per market, each filmed in one take from a PRODUCTION build of the app.

India:          Cases, Bill and policy, Cashless claims, your systems (a note arrives, the claim goes out), Checks,
                and three design choices, each shown on a screen: every code shows why, a person decides when the
                machine is unsure, the rules are yours to change.
United States:  Build a flow, Run notes, US claims, your systems, Checks, and the same three choices.
Both end on a still that assemble7.py adds: where the product stands.

What it is filmed against (see seed7.py, replay_llm.py and prepare.sh beside this file):
- the backend on :8000 with a throw-away CODINGICT_ARTIFACTS and the market set, seeded by seed7.py; synthetic data only;
- the AI second opinion answered by replay_llm.py, which returns only what the live deployment's AI answered for the
  same synthetic note and the same proposed codes, and refuses everything else;
- a stand-in billing system on this machine (scripts/integration/receive_claims.py) that checks each claim's signature;
- `next build && next start -p 3100` with AUTH_DISABLED=1.

The "your systems" scenes are real exchanges, not screen tricks: during the take this script plays the hospital's
system and posts a synthetic HL7 v2 message to the public door (POST /inbound/documents) with the key an admin made
for it, exactly as scripts/integration/send_document.py does; the page then shows it arrive. When the coder sends the
claim, the app delivers it, signed, to the stand-in billing system, and the scene waits for that system's answer.

Each scene lasts at least as long as its narration (durations.json from the voice step). Writes <out>/raw/*.webm and
<out>/marks.json: [[scene, start, end], ...] in seconds from the start of the recording. The time between one scene's
end and the next one's start (a page loading) is left out of the film, and so is a wait inside a scene (see gap):
a scene may therefore have several parts under one name, which the assembly step joins.

    python3 scripts/walkthrough/record7.py /tmp/film7/in /tmp/film7/voice/durations.json IN /tmp/mkv7/key.txt
"""
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

OUT = Path(sys.argv[1])
REHEARSE = bool(os.environ.get("REHEARSE"))      # walk through every scene quickly, no camera, a still at each cut
VOICE = {} if REHEARSE else json.loads(Path(sys.argv[2]).read_text())
MARKET = sys.argv[3]
KEY = Path(sys.argv[4]).read_text().strip()
BASE, API = "http://localhost:3100", "http://localhost:8000"
ROOT = Path(__file__).resolve().parents[2]
CURSOR = (Path(__file__).parent / "cursor.js").read_text()
SAMPLE = "enc-11575"                      # the showcase's straight-through note (synthetic)
MESSAGE = ROOT / "data/demo/interop" / ("in_opd_note_hl7v2.hl7" if MARKET == "IN" else "us_office_note_hl7v2.hl7")
SENDER = "Sunrise HIS (fictional)" if MARKET == "IN" else "Demo Practice EHR (fictional)"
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
    left = need - (now() - marks[-1][1]) - sum(e - s for n, s, e in marks[:-1] if n == name)     # earlier parts count too
    if left > 0:
        pg.wait_for_timeout(int(left * 1000))
    marks[-1][2] = now()
    print("  CUT", name, marks[-1][2], "length", round(marks[-1][2] - marks[-1][1], 1), flush=True)
    if REHEARSE:
        pg.screenshot(path=str(OUT / f"reh-{len(marks):02d}-{name}.jpg"), type="jpeg", quality=80)


def gap(pg, wait=None, ms=0):
    """Leave a wait out of the film: a page loading, or the server answering. The scene goes on after it."""
    name = marks[-1][0]
    marks[-1][2] = now()
    if wait:
        wait()
    if ms:
        pg.wait_for_timeout(ms)
    marks.append([name, now(), None])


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


def get(path):
    return json.loads(urllib.request.urlopen(API + path, timeout=60).read())


def hospital_system_sends() -> dict:
    """What the sending system does: one HTTPS POST to the public door, with its own key. Nothing else."""
    req = urllib.request.Request(BASE + "/inbound/documents", data=MESSAGE.read_bytes(), method="POST",
                                 headers={"Authorization": f"Bearer {KEY}", "Content-Type": "application/octet-stream"})
    reply = json.loads(urllib.request.urlopen(req, timeout=120).read())
    assert reply["status"] == "coded" and "duplicate" not in reply, reply
    print("  the sending system posted", MESSAGE.name, "->", reply["id"], reply["encounter"], flush=True)
    return reply


# ------------------------------------------------------------------------------------------------------- India scenes
def cases_in(pg):
    pg.goto(BASE + "/cases"); pg.wait_for_timeout(1300)
    scene("cases_in")
    hover(pg, pg.get_by_text("Upload documents").first, 700, 900)
    pg.locator("input[type=file]").set_input_files([str(ROOT / "data/demo/showcase/scanned_bill.png"),
                                                    str(ROOT / "ml/tests/fixtures/synthetic_hindi_note.png")])
    for _ in range(40):
        pg.wait_for_timeout(250)
        if pg.locator("tbody tr").count() >= 4:
            break
    pg.wait_for_timeout(600)
    hover(pg, pg.locator("tbody tr", has_text="synthetic_hindi_note").first, 700, 1700)
    hover(pg, pg.locator("tbody tr", has_text="DH-").first, 600, 1500)
    cut(pg, "cases_in")


def bill(pg):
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


def india(pg):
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


# ------------------------------------------------------------------------------------------------ United States scenes
def build_us(pg):
    pg.goto(BASE + "/flows"); pg.wait_for_timeout(1400)
    scene("build_us")
    hover(pg, pg.locator(".journey li").nth(0), 700, 900)
    opener = pg.locator("main a[href='/flows/showcase-coding']", has_text="Open").first
    bring(pg, opener, top=420)
    click(pg, opener, 800, 0)
    gap(pg, ms=2400)
    fit = pg.locator("button[title*='Line the steps up']")
    if fit.count():
        click(pg, fit.first, 600, 900)
    click(pg, pg.get_by_role("button", name="Details", exact=True), 700, 500)
    click(pg, pg.get_by_role("tab", name="Test run"), 600, 400)
    pick_sample(pg)
    click(pg, pg.get_by_role("button", name="Run on the canvas"), 700, 4200)
    hover(pg, pg.locator(".react-flow__node", has_text="LLM secon"), 800, 1300)
    hover(pg, pg.get_by_text("Auto-coded").first, 700, 900)
    cut(pg, "build_us")


def run(pg):
    click(pg, pg.get_by_role("link", name="Run in workbench"), 700, 2200)
    scene("run")
    hover(pg, pg.locator(".journey li").nth(1), 600, 300)
    pick_sample(pg)
    click(pg, pg.get_by_role("button", name="Run flow"), 700, 300)
    gap(pg, lambda: pg.wait_for_selector(".flow-strip", timeout=60000), ms=500)
    bring(pg, pg.locator(".flow-strip"), top=150)
    hover(pg, pg.locator(".flow-step", has_text="LLM second opinion"), 800, 1100)
    codes = pg.get_by_text("ICD-10-CM codes").last
    bring(pg, codes, top=120)
    for title in ("Type 2 diabetes mellitus with other diabetic kidney complication", "Chronic kidney disease, stage 3a"):
        row = pg.get_by_text(title).first
        if row.count():
            click(pg, row, 700, 1300)
    cut(pg, "run")


def us(pg):
    pg.goto(BASE + "/rcm"); pg.wait_for_timeout(1800)
    scene("us")
    hover(pg, pg.get_by_text("Clean claim rate").first, 700, 1300)
    denied = pg.locator("tr.click", has_text="Denied").first
    bring(pg, denied, top=330)
    click(pg, denied, 800, 1500)
    hover(pg, pg.locator("td", has_text="CO-50").first, 800, 1700)
    hover(pg, pg.get_by_text("Work to do").first, 600, 1300)
    click(pg, pg.get_by_role("button", name="Draft appeal"), 800, 2300)
    hover(pg, pg.get_by_text("Files:").first, 700, 1700)
    cut(pg, "us")


# ---------------------------------------------------------------------------------------------------------- both films
def connect(pg, name):
    pg.goto(BASE + "/admin/connections"); pg.wait_for_timeout(1800)
    scene(name)
    hover(pg, pg.locator(".conn-line").first.get_by_text("Works here"), 800, 1700)
    keys = pg.get_by_role("heading", name="Systems that send documents")
    bring(pg, keys, top=96)
    hover(pg, pg.locator("tbody tr", has_text=SENDER).first.get_by_text("In use"), 800, 1800)
    hover(pg, pg.get_by_text("Nothing has arrived yet").first, 700, 900)
    reply = hospital_system_sends()                       # the hospital's system, outside the browser, posts its note
    row = pg.locator("tbody tr", has_text="Open " + reply["encounter"]["encounter_id"])
    row.wait_for(timeout=15000)                           # the page looks for arrivals every few seconds
    pg.wait_for_timeout(700)
    bring(pg, pg.get_by_role("heading", name="Received from your systems"), top=250)
    hover(pg, row.get_by_text("Coded, waiting for a coder"), 800, 2200)
    hover(pg, row.get_by_role("link"), 700, 900)
    cut(pg, name)
    return reply["encounter"]["encounter_id"]


def deliver(pg, name, eid):
    click(pg, pg.get_by_role("link", name=f"Open {eid}"), 500, 2400)
    scene(name)
    approve = pg.get_by_role("button", name="Approve as proposed")
    bring(pg, approve, top=420)
    click(pg, approve, 900, 2200)
    send = pg.get_by_role("button", name="Send to the billing system")
    bring(pg, send, top=330)
    click(pg, send, 800, 1100)
    gap(pg, lambda: pg.get_by_text("Delivered: the billing system confirmed it.").wait_for(timeout=30000))
    hover(pg, pg.get_by_text("Delivered: the billing system confirmed it."), 600, 1700)
    gap(pg, lambda: pg.goto(BASE + "/admin/connections"), ms=1700)
    hover(pg, pg.locator(".conn-line", has_text="Your claims or billing system").get_by_text("Works here"), 800, 1500)
    plain = pg.locator(".conn-line", has_text="National Health Claims Exchange") if MARKET == "IN" else \
        pg.locator(".conn-line", has_text="Professional claims, eligibility and status questions")
    bring(pg, plain, top=330)
    hover(pg, plain.get_by_text("Not built" if MARKET == "IN" else "Sandbox only"), 800, 1500)
    cut(pg, name)


def checks(pg):
    pg.goto(BASE + "/qa"); pg.wait_for_timeout(1300)
    scene("checks")
    hover(pg, pg.get_by_text("Intelligence Assurance").first, 600, 1100)
    click(pg, pg.get_by_role("button", name="Draw this week's sample"), 800, 2600)
    hover(pg, pg.locator("tbody tr").first, 600, 900)
    gap(pg, lambda: pg.goto(BASE + "/intelligence"), ms=1500)
    hover(pg, pg.get_by_text("Finalized without a person").first, 700, 1100)
    hover(pg, pg.get_by_text("Assurance: serious findings").first, 700, 1400)
    cut(pg, "checks")


def smart(pg, finalized):
    """Three design choices, each shown on a screen: why a code was chosen, who decides, who may change the rules."""
    pg.goto(BASE + f"/queue?id={finalized}"); pg.wait_for_timeout(2200)
    bring(pg, pg.get_by_text("ICD-10-CM codes").last, top=110)
    scene("smart1")
    pg.wait_for_timeout(2600)                             # the line begins before anything moves
    for title in ("Type 2 diabetes mellitus with other diabetic kidney complication", "Chronic kidney disease, stage 3a",
                  "Long term (current) use of insulin"):
        row = pg.get_by_text(title).first
        if row.count():
            click(pg, row, 800, 1500)
    cut(pg, "smart1")

    pg.goto(BASE + "/queue"); pg.wait_for_timeout(1500)
    scene("smart2")
    click(pg, pg.locator("tbody tr", has_text="Cardiology").first, 900, 1700)
    why = pg.locator("ul.reasons li")
    hover(pg, why.nth(0), 800, 1900)
    hover(pg, pg.get_by_role("button", name="Approve as proposed"), 900, 1400)
    cut(pg, "smart2")

    pg.goto(BASE + "/flows/showcase-coding"); pg.wait_for_timeout(2600)
    fit = pg.locator("button[title*='Line the steps up']")
    if fit.count():
        fit.first.click(); pg.wait_for_timeout(900)
    scene("smart3")
    hover(pg, pg.locator(".react-flow__node", has_text="LLM secon").first, 900, 1200)
    hover(pg, pg.locator(".react-flow__node", has_text="Human").first, 800, 1300)
    gap(pg, lambda: pg.goto(BASE + "/admin/setup"), ms=1500)
    hover(pg, pg.get_by_text("In force today").first, 600, 700)
    hover(pg, pg.get_by_text("approved:").first, 700, 1600)
    cut(pg, "smart3")


with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/google-chrome",
                          args=["--no-sandbox", "--force-device-scale-factor=1", "--no-proxy-server", "--disable-background-networking",
                                "--disable-sync", "--disable-component-update", "--no-first-run", "--disable-default-apps"])
    finalized = next(c["encounter_id"] for c in get("/showcase")["cases"] if c["key"] == "auto-endocrine")
    pages = ["/cases", "/billing", "/tpa"] if MARKET == "IN" else ["/flows", "/flows/showcase-coding", "/?flow=showcase-coding", "/rcm"]
    w = b.new_page(viewport={"width": 1280, "height": 720})
    for u in pages + ["/admin/connections", f"/queue?id={finalized}", "/queue", "/qa", "/intelligence", "/flows/showcase-coding",
                      "/admin/setup"]:                                              # warm every page; reads only
        w.goto(BASE + u); w.wait_for_timeout(2200)
    w.close()
    (OUT / "raw").mkdir(parents=True, exist_ok=True)
    ctx = b.new_context(viewport={"width": 1280, "height": 720}) if REHEARSE else \
        b.new_context(viewport={"width": 1280, "height": 720}, record_video_dir=str(OUT / "raw"),
                      record_video_size={"width": 1280, "height": 720})
    ctx.add_init_script(CURSOR)
    pg = ctx.new_page(); T0[0] = time.time()
    if MARKET == "IN":
        cases_in(pg); bill(pg); india(pg)
        eid = connect(pg, "connect_in"); deliver(pg, "deliver_in", eid)
    else:
        build_us(pg); run(pg); us(pg)
        eid = connect(pg, "connect_us"); deliver(pg, "deliver_us", eid)
    checks(pg)
    smart(pg, finalized)
    pg.wait_for_timeout(500)
    ctx.close(); b.close()
(OUT / "marks.json").write_text(json.dumps(marks))
print(json.dumps(marks))
