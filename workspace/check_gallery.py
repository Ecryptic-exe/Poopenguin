"""Replay Poopenguin's bilingual local gallery without any HTTP access."""

from pathlib import Path

PREVIEW = Path(__file__).resolve().parents[1] / "preview"


def check_gallery(browser, *, capture=False):
    context = browser.new_context(
        viewport={"width": 390, "height": 844},
        locale="zh-TW",
        service_workers="block",
        offline=True,
    )
    errors = []
    page = context.new_page()
    page.on("pageerror", lambda error: errors.append(str(error)))
    page.on("requestfailed", lambda req: errors.append(req.url[:90]))
    page.route(
        "**/*",
        lambda route: route.continue_()
        if route.request.url.startswith(("file:", "data:"))
        else route.abort(),
    )
    here = (PREVIEW / "index.html").as_uri()
    page.set_default_timeout(5000)

    def resize(width):
        page.set_viewport_size({"width": width, "height": 844})
        overflow = page.evaluate("""() => [...document.querySelectorAll('html,body,header,nav,.head,.dc,.by,.embed,.desc,.msg,.field,.row,details,.opt,.ctrl,.form-card')]
          .filter(el=>el.clientWidth>0&&el.scrollWidth>el.clientWidth+2)
          .map(el=>[el.className,el.clientWidth,el.scrollWidth,el.textContent.slice(0,36)])""")
        assert not overflow, (width, overflow)
        assert page.locator(".dc").evaluate_all("""els=>els.every(el=> {
            const r=el.getBoundingClientRect(); return r.left>=-0.5 && r.right<=innerWidth+0.5;
        })"""), width
        assert page.locator(".gallery img").evaluate_all(
            "(images)=>images.every(el=>el.naturalWidth>0)"
        ), "Missing local artwork"

    def card(name):
        return page.locator(f'article[data-orig="{name}"]')

    def activate(area, key):
        button = area.locator(key)
        if not button.is_visible():
            button.locator("xpath=ancestor::details/summary").click()
        button.click()

    def inspect_form(area, default):
        activate(area, "[data-form]")
        assert page.locator(".form-card").is_visible()
        assert page.locator("#query").input_value() == default
        assert not page.locator("#query").is_editable()
        page.keyboard.press("Escape")
        assert not page.locator(".form-card").is_visible()

    def screenshot(name):
        if capture:
            page.screenshot(
                path=str(PREVIEW / (name + ".png")),
                full_page=True,
                animations="disabled",
            )

    for language in ("zh-TW", "en"):
        page.goto(here)
        page.locator("#en" if language == "en" else "#zh").click()
        page.locator(".gallery article").first.wait_for()
        for n in (0, 1, 2, 3):
            page.locator(f"[data-tab='{n}']").click()
            assert page.locator("article").count() >= 3
            for width in (320, 360, 390, 412, 768, 797, 1024, 1151, 1400):
                resize(width)
        page.locator("[data-tab='0']").click()
        resize(1400)
        screenshot(language)
        resize(320)
        chart = card("chart")
        inspect_form(chart, "")
        activate(chart, "[data-go='direct-mirror']")
        assert "MIRROR" in chart.inner_text()
        chart.locator("[data-asset]").click()
        assert page.locator("dialog[open] img").is_visible()
        page.keyboard.press("Escape")
        activate(chart, "[data-go='mirror']")
        assert "MIRROR" in chart.inner_text()
        activate(chart, "[data-go='chart-song']")
        assert "MIRROR" not in chart.inner_text()
        score = card("score")
        assert score.locator(".private").count() == 1
        inspect_form(score, "")
        activate(score, "[data-go='score-EXP']")
        activate(score, "[data-go='score-song-EXP']")
        assert "EXPERT" in score.inner_text().upper()
        inspect_form(card("song"), "Skyline Arcade")
        lookup = card("song_search")
        assert "id:2765" in lookup.inner_text()
        assert lookup.locator(".private").count() == 1
        inspect_form(lookup, "ず")
        activate(lookup, "[data-go='song_search-1']")
        before = lookup.locator(".msg").inner_text()
        activate(lookup, "[data-go^='result-']:first-child")
        assert lookup.locator(".embed").count()
        resize(320)
        activate(lookup, ".ctrl[data-go='song_search-1']")
        assert lookup.locator(".msg").inner_text() == before
        activate(lookup, ".ctrl[data-go='song_search']")
        page.locator("[data-tab='2']").click()
        linked = card("account-linked")
        assert "NET" in linked.inner_text() and "Mira" in linked.inner_text()
        assert linked.locator(".private").is_visible()
        activate(linked, ".ctrl[data-go='account-settings']")
        activate(linked, ".ctrl[data-go='account-linked']")
        assert "Mira" in linked.inner_text()
        assert linked.locator(".head code").inner_text() == "/account"
        page.locator("[data-tab='0']").click()
        activate(lookup, "[data-go='result-2765']")
        activate(lookup, "[data-analysis='2765']")
        page.locator("#cards .embed").wait_for()
        assert page.locator("#pick").input_value() == "2765"
        assert page.locator("html").get_attribute("lang").startswith(language[:2])
    for suffix, song in (("#rates", "2765"), ("?tab=4", "2888"), ("#mixed", "2888")):
        page.goto(here + suffix, wait_until="commit")
        page.wait_for_url("**/analysis.html*")
        page.locator("#cards .embed").wait_for()
        assert page.locator("#pick").input_value() == song
    page.set_viewport_size({"width": 1280, "height": 850})
    screenshot("mixed")
    assert not errors, errors
    print(
        "Gallery passed: 2 languages / 4 tabs / 9 widths, query defaults, mirror, score difficulty, account, search return, analysis and old links"
    )
    context.close()
