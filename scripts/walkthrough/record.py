"""Records web/public/walkthrough.mp4 from the REAL running app (no mock-ups).

Needs: backend on :8000 and `next dev -p 3100` with AUTH_DISABLED=1, demo data only,
a few synthetic notes already run so the review queue is not empty, Chrome, ffmpeg, Pillow.
Run with the system python that has playwright, then encode:
  ffmpeg -i raw/*.webm -vf fps=30,format=yuv420p -c:v libx264 -crf 22 -preset veryfast -movflags +faststart -an walkthrough.mp4
The scene start times it prints (MARK lines) are the voice cue times in web/components/IntroVideo.tsx.
"""
from PIL import Image, ImageDraw, ImageFont
_f = ImageFont.truetype("DejaVuSans.ttf", 30)
_im = Image.new("RGB", (1400, 300), "white"); _d = ImageDraw.Draw(_im)
for _i, _l in enumerate(["Assessment: acute bronchitis, cough and fever 3 days", "Plan: rest, fluids, follow up in one week", "Exam: lungs clear, temperature 38.4 C"]):
    _d.text((30, 20 + _i * 55), _l, fill="black", font=_f)
_im.save("/tmp/film/scan.png")
import json, math, time, sys
from playwright.sync_api import sync_playwright
BASE="http://localhost:3100"
CURSOR = """
(()=>{ if(window.__cur) return; window.__cur=1;
 const c=document.createElement('div'); c.id='__cur';
 c.style.cssText='position:fixed;left:-40px;top:-40px;width:26px;height:26px;z-index:2147483647;pointer-events:none;transition:none';
 c.innerHTML='<svg width="26" height="26" viewBox="0 0 24 24"><path d="M4 2l15 9-6.5 1.6L9.6 19z" fill="#13262a" stroke="#fff" stroke-width="1.6" stroke-linejoin="round"/></svg>';
 const add=()=>document.documentElement.appendChild(c); if(document.documentElement) add(); else document.addEventListener('DOMContentLoaded',add);
 addEventListener('mousemove',e=>{c.style.left=e.clientX-4+'px';c.style.top=e.clientY-2+'px'},true);
 addEventListener('mousedown',e=>{const r=document.createElement('div');
  r.style.cssText=`position:fixed;left:${e.clientX-18}px;top:${e.clientY-18}px;width:36px;height:36px;border-radius:50%;border:3px solid #f6d34a;z-index:2147483646;pointer-events:none;transition:transform .45s ease-out,opacity .45s ease-out`;
  document.documentElement.appendChild(r); requestAnimationFrame(()=>{r.style.transform='scale(1.9)';r.style.opacity='0'}); setTimeout(()=>r.remove(),520)},true);
})();
"""
marks=[]; T0=[0]
def mark(name): marks.append((name, round(time.time()-T0[0],1))); print("MARK",name,marks[-1][1],flush=True)
pos=[640,360]
def ease(t): return t*t*(3-2*t)
def move(pg,x,y,ms=650):
    n=max(8,int(ms/16)); x0,y0=pos
    for i in range(1,n+1):
        t=ease(i/n); pg.mouse.move(x0+(x-x0)*t, y0+(y-y0)*t); pg.wait_for_timeout(16)
    pos[0],pos[1]=x,y
def center(loc):
    loc.scroll_into_view_if_needed(); b=loc.bounding_box(); return b["x"]+b["width"]/2, b["y"]+b["height"]/2
def click(pg,loc,ms=650,after=350):
    x,y=center(loc); move(pg,x,y,ms); pg.wait_for_timeout(120); pg.mouse.click(x,y); pg.wait_for_timeout(after)
def hover(pg,loc,ms=600):
    x,y=center(loc); move(pg,x,y,ms)
def scroll(pg,dy,steps=40,dt=16):
    for _ in range(steps): pg.mouse.wheel(0,dy/steps); pg.wait_for_timeout(dt)

with sync_playwright() as p:
    b=p.chromium.launch(executable_path="/usr/bin/google-chrome",args=["--no-sandbox","--force-device-scale-factor=1"])
    # warm up routes so compile time is not filmed
    w=b.new_page(viewport={"width":1280,"height":720})
    for u in ["/","/queue","/flows","/flows/autonomous-coding"]:
        w.goto(BASE+u); w.wait_for_timeout(2500)
    w.close()
    ctx=b.new_context(viewport={"width":1280,"height":720}, record_video_dir="/tmp/film/raw", record_video_size={"width":1280,"height":720})
    ctx.add_init_script(CURSOR)
    pg=ctx.new_page(); T0[0]=time.time()
    pg.goto(BASE+"/"); pg.wait_for_timeout(1500)
    # collapse nothing; start
    mark("upload")
    pg.wait_for_timeout(600)
    btn=pg.get_by_role("button",name="Choose file")
    x,y=center(btn); move(pg,x,y,900); pg.wait_for_timeout(250)
    pg.mouse.click(x,y)  # chooser is intercepted below
    pg.wait_for_timeout(300)
    pg.set_input_files("input[type=file]","/tmp/film/scan.png")
    pg.wait_for_timeout(4200)
    hover(pg, pg.locator(".intake").first, 800); pg.wait_for_timeout(1400)
    mark("run")
    ta=pg.locator("textarea").first
    sel=pg.locator("select").nth(1); click(pg,sel,700,200); 
    pg.keyboard.press("Escape")
    sel.select_option(index=2); pg.wait_for_timeout(1500)
    click(pg,pg.get_by_role("button",name="Run flow"),800,300)
    pg.wait_for_timeout(2800)
    scroll(pg,330,45); pg.wait_for_timeout(1800)
    hover(pg, pg.locator("main").get_by_text("Path:").first, 700); pg.wait_for_timeout(1400)
    scroll(pg,520,60); pg.wait_for_timeout(2600)
    mark("flow")
    click(pg,pg.locator(".side a[href='/flows']"),800,900)
    click(pg,pg.locator("main a:has-text('Open')").first,800,2000)
    click(pg,pg.get_by_role("button",name="Steps",exact=True),700,700)
    fit=pg.locator("button[title*='it view' i], button[aria-label*='it view' i], button[title*='Fit' i]")
    if fit.count(): click(pg,fit.first,500,900)
    click(pg,pg.get_by_role("button",name="Details",exact=True),700,600)
    click(pg,pg.get_by_role("tab",name="Test run"),600,500)
    click(pg,pg.get_by_role("button",name="Run on the canvas"),700,300)
    pg.wait_for_timeout(3600)
    hover(pg,pg.locator(".react-flow__node").nth(5),800); pg.wait_for_timeout(1800)
    mark("review")
    click(pg,pg.locator(".side a[href='/queue']"),900,1200)
    click(pg,pg.locator("tbody tr").nth(1),800,2200)
    scroll(pg,260,40); pg.wait_for_timeout(2200)
    mark("nuclei")
    click(pg,pg.get_by_text("Ask",exact=True),900,1300)
    ta2=pg.locator("textarea[placeholder^='Ask']"); click(pg,ta2,600,300)
    pg.keyboard.type("find a code for type 2 diabetes with kidney disease",delay=42); pg.wait_for_timeout(500); pg.keyboard.press("Enter")
    pg.wait_for_timeout(4200)
    mark("end")
    pg.wait_for_timeout(1500)
    ctx.close(); b.close()
json.dump(marks,open("/tmp/film/marks.json","w"))
