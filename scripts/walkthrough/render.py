# Renders web/public/walkthrough.mp4. Copy index.html here to /tmp/walk with sg.woff2 and jb.woff2 (the @fontsource-variable schibsted-grotesk and jetbrains-mono latin woff2 files) and nuclei.png, then run this file.
import subprocess, os
from playwright.sync_api import sync_playwright
SC=[(0,7),(7,14),(14,22),(22,32),(32,40),(40,47),(47,56)]
FPS=30
os.makedirs("/tmp/walk/seg",exist_ok=True)
with sync_playwright() as p:
    b=p.chromium.launch(executable_path="/usr/bin/google-chrome",args=["--no-sandbox","--allow-file-access-from-files"]); pg=b.new_page(viewport={"width":1280,"height":720})
    pg.goto("file:///tmp/walk/index.html"); pg.wait_for_timeout(800)
    for i,(a,e) in enumerate(SC):
        tmp=f"/tmp/walk/seg/s{i}.part.mp4"
        ff=subprocess.Popen(["ffmpeg","-y","-v","error","-f","image2pipe","-framerate",str(FPS),"-i","-","-c:v","libx264","-crf","24","-preset","veryfast","-pix_fmt","yuv420p","-r",str(FPS),tmp],stdin=subprocess.PIPE)
        for f in range((e-a)*FPS):
            pg.evaluate(f"draw({a+f/FPS})")
            ff.stdin.write(pg.screenshot(type="jpeg",quality=92))
        ff.stdin.close()
        if ff.wait()==0: os.rename(tmp,f"/tmp/walk/seg/s{i}.mp4")
        print("scene",i,"done",flush=True)
    b.close()
