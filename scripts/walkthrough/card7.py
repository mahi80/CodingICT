"""Draw the films' closing card: closing_card.html to closing_card.png (1280 x 720), with Chrome.

    cd web && npm ci && cd .. && python3 scripts/walkthrough/card7.py

The card says where the product stands. When that changes, change the words in closing_card.html, the "close" line in
narration7.json and its caption in assemble7.py together, and draw the card again.
"""
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

HERE = Path(__file__).resolve().parent
with sync_playwright() as p:
    b = p.chromium.launch(executable_path="/usr/bin/google-chrome", args=["--no-sandbox", "--allow-file-access-from-files"])
    page = b.new_page(viewport={"width": 1280, "height": 720}, device_scale_factor=1)
    page.goto((HERE / "closing_card.html").as_uri())
    page.evaluate("document.fonts.ready")
    page.wait_for_timeout(400)
    loaded = page.evaluate("[...document.fonts].filter(f => f.status === 'loaded').map(f => f.family)")
    size = page.evaluate("[document.documentElement.scrollWidth, document.documentElement.scrollHeight]")
    if sorted(loaded) != ["JB", "SG"] or size != [1280, 720]:
        b.close()
        sys.exit(f"the card was not drawn: fonts loaded {loaded} (run npm ci in web/), page size {size}")
    page.screenshot(path=str(HERE / "closing_card.png"))
    b.close()
print("wrote", HERE / "closing_card.png")
