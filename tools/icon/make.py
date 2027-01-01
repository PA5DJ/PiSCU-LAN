"""Draws the icon of the web interface: the scope, with the line where the radio is tuned.

Needs Playwright and Microsoft Edge, as tools/screenshots. From the repository root: python tools/icon/make.py
"""

import math
from pathlib import Path

from playwright.sync_api import sync_playwright

OUT = Path(__file__).resolve().parents[2] / "src/piscu_lan/web/static"
PEAKS = ((256, 190, 26), (150, 58, 18), (356, 84, 18))  # middle, height, width


def svg(radius: int) -> str:
    line = " L".join(f"{x} {322 - sum(h * math.exp(-(((x - c) / w) ** 2)) for c, h, w in PEAKS):.0f}" for x in range(84, 429, 6))
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512">'
        '<linearGradient id="b" x1="0" y1="0" x2="0" y2="1"><stop stop-color="#128097"/><stop offset="1" stop-color="#083c47"/></linearGradient>'
        f'<rect width="512" height="512" rx="{radius}" fill="url(#b)"/>'
        f'<path d="M{line} L426 400 L84 400 Z" fill="#8fe6f2" opacity=".28"/>'
        f'<g fill="none" stroke="#fff" stroke-linecap="round" stroke-linejoin="round"><path d="M{line}" stroke-width="20"/>'
        '<path d="M84 400H426" stroke-width="14" opacity=".55"/><path d="M306 104V400" stroke="#ff6a3d" stroke-width="16"/></g></svg>\n'
    )


def main() -> None:
    (OUT / "icon.svg").write_text(svg(108), encoding="utf-8", newline="\n")
    with sync_playwright() as pw:
        browser = pw.chromium.launch(channel="msedge")
        # Phones cut the last one into their own shape, so it fills the square.
        for name, size, radius in (("icon-192.png", 192, 108), ("icon-512.png", 512, 108), ("icon-full.png", 512, 0)):
            page = browser.new_page(viewport={"width": size, "height": size})
            page.set_content(f"<style>body {{ margin: 0 }} svg {{ display: block; width: {size}px }}</style>{svg(radius)}")
            page.screenshot(path=OUT / "icons" / name, omit_background=True)
        browser.close()


if __name__ == "__main__":
    main()
