"""Real local web template with a synthetic router and no credentials."""

import threading
from unittest.mock import patch

import os
from playwright.sync_api import sync_playwright
import ui_fixture_server as fixture


def main(output=None):
    server = fixture.FixtureHTTPServer(("127.0.0.1", 0), fixture.FixtureHandler)
    base = f"http://127.0.0.1:{server.server_port}"
    real = fixture.web_form_template.render_web_form

    def render(*args, **kw):
        kw["start_button_label"] = ""
        kw["mini_available"] = True
        kw["quick_start_note"] = (
            "Переключение прокси действует на все устройства домашней сети."
        )
        return real(*args, **kw)

    assert "/mini-access" not in fixture._page_html()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    errors = []
    try:
        with patch.object(
            fixture.web_form_template, "render_web_form", render
        ), sync_playwright() as pw:
            browser = pw.chromium.launch(channel=os.environ.get("MINI_BROWSER", "msedge") or None)
            page = browser.new_page(viewport={"width": 390, "height": 844})
            page.set_default_timeout(6000)
            page.on("pageerror", lambda e: errors.append(str(e)[:90]))
            page.route(
                "**/*",
                lambda r: r.continue_()
                if r.request.url.startswith(base + "/")
                else r.abort(),
            )
            page.goto(base + "/", wait_until="domcontentloaded")
            box = page.locator(".quick-start-card")
            box.wait_for()
            buttons = box.locator(".quick-start-actions button")
            assert buttons.all_inner_texts() == ["Выключить прокси", "Mini App"]
            assert page.locator('[action="/mini-access"]').count() == 1
            for width, height in [
                (320, 690),
                (360, 740),
                (390, 844),
                (430, 900),
                (768, 980),
                (812, 375),
                (1120, 1000),
                (1440, 950),
            ]:
                page.set_viewport_size(dict(width=width, height=height))
                page.wait_for_timeout(220)
                style = buttons.evaluate_all("""buttons=>buttons.map(el=>{
                 const s=getComputedStyle(el),r=el.getBoundingClientRect();
                 return {x:r.left,y:r.top,w:r.width,h:r.height,look:[s.backgroundColor,s.color,s.fontWeight,s.fontSize,s.borderRadius],crop:el.scrollWidth>el.clientWidth+1}
                })""")
                a, b = style
                inside = box.evaluate("e=>e.scrollWidth<=e.clientWidth+1")
                if width <= 430:
                    assert a["h"] >= 44
                assert inside and not a["crop"] and not b["crop"], (width, style)
                assert (
                    a["look"] == b["look"]
                    and abs(a["w"] - b["w"]) < 1
                    and abs(a["h"] - b["h"]) < 1
                ), (width, style)
                assert min(a["x"], b["x"]) >= 0 and b["x"] + b["w"] <= width + 1
                assert abs(a["y"] - b["y"]) < 1 or b["y"] >= a["y"] + a["h"]
                print(
                    "Web",
                    width,
                    round(a["w"]),
                    round(a["h"]),
                    "row" if abs(a["y"] - b["y"]) < 1 else "stack",
                )
                if output and width in (390, 1440):
                    box.screenshot(path=output / f"web-{width}.png")
            changes = []

            def switch(route):
                body = route.request.post_data or ""
                assert route.request.method == "POST" and "csrf_token=" in body
                target = "off" if "paused=1" in body else "telegram_only" if "paused=2" in body else "normal"
                changes.append(target)
                route.fulfill(json={"ok": True, "proxy_mode": target, "proxy_paused": target != "normal",
                                    "proxy_revision": str(len(changes))})

            page.route(base + "/proxy_pause", switch)
            buttons.first.click()
            page.locator("#confirm-cancel").click()
            assert not changes
            for label in ("Включить прокси", "Выключить прокси"):
                buttons.first.click()
                page.locator("#confirm-accept").click()
                box.get_by_text(label, exact=True).wait_for()
            for width in (360, 390, 768, 1366):
                page.set_viewport_size({"width": width,"height": 844})
                buttons.first.click()
                page.keyboard.press("Escape")
                buttons.first.click()
                page.locator("#confirm-alt").click()
                box.get_by_text("Только Telegram", exact=True).wait_for()
                buttons.first.click()
                page.locator("#confirm-accept").click()
                box.get_by_text("Выключить прокси", exact=True).wait_for()
            assert changes == ["off", "normal"] + ["telegram_only","normal"] * 4
            page.route(
                base + "/mini-access*",
                lambda r: r.fulfill(status=200, body="OK", content_type="text/plain"),
            )
            with page.expect_request(lambda req: "/mini-access" in req.url) as info:
                buttons.nth(1).click()
            assert info.value.method == "GET" and not info.value.post_data
            assert not errors, errors
            page.unroute_all(behavior="ignoreErrors")
            browser.close()
    finally:
        server.shutdown()
        server.server_close()


if __name__ == "__main__":
    main()
