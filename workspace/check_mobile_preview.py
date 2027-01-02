"""Check the generated phone preview with an isolated, offline Chromium profile."""

from __future__ import annotations

import argparse
import os
import tempfile
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
PREVIEW = ROOT / "preview"


def check(browser, *, capture=False):
    context = browser.new_context(
        viewport={"width": 390, "height": 844},
        locale="zh-TW",
        service_workers="block",
        offline=True,
    )
    errors = []
    page = context.new_page()
    page.on("pageerror", lambda e: errors.append(str(e)))
    page.on("requestfailed", lambda req: errors.append(req.url[:90]))
    page.route(
        "**/*",
        lambda route: route.continue_()
        if route.request.url.startswith(("file:", "data:"))
        else route.abort(),
    )
    page.goto((PREVIEW / "analysis.html").as_uri(), wait_until="load")
    page.set_default_timeout(4000)
    page.locator("#cards .embed").wait_for()

    def expect(*words):
        body = page.locator("#cards").inner_text()
        for word in words:
            assert word in body, (word, body[:360])

    def resize(width):
        page.set_viewport_size({"width": width, "height": 844})
        overflow = page.evaluate("""() => [...document.querySelectorAll('html, body, .preview, .embed, .field, .row, .credit, .bar, #inside, #cards, #rows, h2, .body')]
            .filter(el=>el.clientWidth>0&&el.scrollWidth>el.clientWidth+1).map(el=>[el.className,el.clientWidth,el.scrollWidth])""")
        assert not overflow, (width, overflow)

    def grab(name):
        if capture:
            page.screenshot(
                path=str(PREVIEW / ("analysis-mobile" + name + ".png")),
                full_page=True,
                animations="disabled",
            )

    expect("hyperreality", "1,650", "7,569", "17.00")
    for width in (320, 360, 390, 412, 768, 810, 1024, 1400):
        resize(width)
    resize(390)
    grab("")
    page.get_by_role("button", name="放大圖表").click()
    assert page.locator("dialog").is_visible()
    page.keyboard.press("Escape")
    page.get_by_role("button", name="完整圖").click()
    assert page.locator("#cards img").evaluate("(el)=>el.naturalHeight") > 1000
    page.get_by_role("button", name="實力分組").click()
    expect("Rating 17.7")
    assert page.locator("#cards img").count() == 0
    page.locator("#rows select").filter(
        has=page.locator('option[value="next_page"]')
    ).select_option("next_page")
    expect("Rating 17.0")
    page.locator("#rows select").filter(
        has=page.locator('option[value="rec"]')
    ).select_option("rec")
    assert "Chunilib" not in page.locator("#cards").inner_text()
    page.locator("#rows select").filter(
        has=page.locator('option[value="EXP"]')
    ).select_option("EXP")
    expect("EXPERT")
    page.get_by_role("button", name="返回單曲").click()
    assert "hyperreality" in page.locator("#cards").inner_text()
    page.locator("#rows select").filter(
        has=page.locator('option[value="tab:rating"]')
    ).select_option("tab:rating")
    expect("EXPERT")
    page.locator("#pick").select_option("2765")
    page.locator("[data-lang=en]").click()
    expect("1,757", "9,952", "FC")
    for width in (320, 360, 390, 412, 768, 812, 1024, 1400):
        resize(width)
    resize(390)
    grab("-en")
    for sid, txt in (("2966", "15.0"), ("2880", "14.4"), ("50", "Chunirec")):
        page.locator("#pick").select_option(sid)
        expect(txt)
        resize(320)
    assert page.locator("#cards img").count() == 0
    page.get_by_role("button", name="Back to song").click()
    page.locator("[data-lang=zh]").click()
    page.locator("#pick").select_option("2888")
    page.get_by_role("button", name="推估分").click()
    expect("P50")
    resize(320)
    assert not errors, errors
    print(
        browser.version,
        "360/390/412 and desktop layout, bilingual switching, zoom, pages, difficulty, fallback, return passed",
    )
    context.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--chromium", type=Path)
    parser.add_argument("--capture", action="store_true")
    parser.add_argument(
        "--gallery", action="store_true", help="Also replay the main gallery"
    )
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix=".offline-browser-", dir=ROOT) as tmp:
        folder = Path(tmp).resolve()
        assert folder.parent == ROOT and folder.name.startswith(".offline-browser-")
        with (
            patch.dict(os.environ, {"TEMP": tmp, "TMP": tmp, "TMPDIR": tmp}),
            sync_playwright() as runtime,
        ):
            browser = runtime.chromium.launch(
                executable_path=args.chromium,
                headless=True,
                args=[
                    "--disable-background-networking",
                    "--disable-component-update",
                    "--disable-sync",
                    "--disable-extensions",
                    "--no-first-run",
                    "--no-default-browser-check",
                    "--host-resolver-rules=MAP * ~NOTFOUND",
                ],
            )
            try:
                check(browser, capture=args.capture)
                if args.gallery:
                    if __package__:
                        from .check_gallery import check_gallery
                    else:
                        from check_gallery import check_gallery
                    check_gallery(browser, capture=args.capture)
            finally:
                browser.close()


if __name__ == "__main__":
    main()
