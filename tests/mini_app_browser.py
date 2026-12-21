"""Browser test with an isolated local upstream and synthetic Telegram data."""

import http.client
from urllib.parse import urlencode, urlsplit
from playwright.sync_api import sync_playwright
from test_mini_app import stand, evidence


def main(output=None):
    srv = stand()
    runtime = srv.runtime
    fixture = runtime.api.b
    from service_routes import route_service_items
    from types import SimpleNamespace

    fixture.bot_polling = True
    fixture.APP_VERSION_LABEL = "1.1100 · стенд"
    fixture._route_tools_runtime = lambda: SimpleNamespace(
        service_items=route_service_items
    )
    fixture._service_route_summary = lambda: {
        v["id"]: dict(
            complete_protocols=["vless2" if v["id"] == "youtube" else "vless"],
            partial_protocols=[],
        )
        for v in route_service_items()
    }
    runtime.api.intersections = lambda signature: dict(
        files=0,
        shared=1,
        runtime=2,
        conflicts=2,
        truncated=False,
        overlaps=[
            {"routes": ["vless", "vless2"], "matches": 1, "traffic": "tcp"},
            {"routes": ["vless", "vless2"], "matches": 1, "traffic": "udp"},
        ],
    )
    origin = runtime.config["origin"]
    errors = []
    paths = []

    def gateway(route):
        req = route.request
        if not req.url.startswith(origin + "/"):
            errors.append("outside")
            return route.abort()
        url = urlsplit(req.url)
        head = {
            k: v
            for k, v in req.all_headers().items()
            if k not in ("host", "content-length", "connection", "accept-encoding")
        }
        head.pop("origin", None)
        head.update({"Host": "127.0.0.1", "Accept-Encoding": "identity"})
        conn = http.client.HTTPConnection("127.0.0.1", srv.server_port, timeout=10)
        conn.request(
            req.method,
            url.path + ("?" + url.query if url.query else ""),
            req.post_data_buffer,
            head,
        )
        r = conn.getresponse()
        paths.append((url.path, r.status))
        data = r.read()
        if any(v.encode() in data for v in [fixture.token, *fixture.keys]):
            errors.append("leak")
        route.fulfill(status=r.status, headers=dict(r.getheaders()), body=data)
        conn.close()

    try:
        with sync_playwright() as pw:
            br = pw.chromium.launch(channel="msedge")
            page = br.new_page(viewport={"width": 390, "height": 844})
            page.set_default_timeout(6000)
            page.on("pageerror", lambda e: errors.append(str(e)[:150]))
            page.route("**/*", gateway)

            def hit(k):
                page.locator('[data-a="' + k + '"]:visible').first.click()

            def contains(s):
                page.get_by_text(s, exact=False).first.wait_for()

            page.goto(origin + "/")
            contains("Откройте /mini")
            page.goto("about:blank")
            page.goto(
                origin + "/#" + urlencode(dict(tgWebAppData=evidence(fixture.token)))
            )
            contains("В сети")
            assert "#" not in page.url

            def verify_icons(count):
                icons = page.locator("#view .service-icon img")
                assert icons.count() == count, icons.count()
                for img in icons.all():
                    assert img.evaluate("el=>el.decode().then(()=>el.naturalWidth>0)")
                assert len(set(icons.evaluate_all("els=>els.map(e=>e.src)"))) == count
                assert not page.get_by_text("Мало памяти", exact=True).count()
                assert page.evaluate(
                    "document.documentElement.scrollWidth<=innerWidth+1"
                )

            contains("Работает")
            verify_icons(3)
            if output:
                page.screenshot(path=output / "home.png")
            hit("route:chatgpt_services")
            page.locator("#modal[open]").wait_for()
            hit("close")
            hit("go:routes")
            contains("Chrome Remote Desktop")
            verify_icons(13)
            assert page.locator(".service-icon").evaluate_all(
                "els=>els.every(e=>getComputedStyle(e).backgroundColor==='rgb(9, 21, 33)')"
            )
            if output:
                page.set_viewport_size(dict(width=390, height=1220))
                page.screenshot(path=output / "services-all.png")
            for width in (320, 360, 390, 430, 768, 1120):
                page.set_viewport_size(dict(width=width, height=844))
                assert page.evaluate(
                    "document.querySelector('#view').scrollWidth<=document.querySelector('#view').clientWidth+1"
                )
            page.set_viewport_size(dict(width=390, height=844))
            if output:
                page.screenshot(path=output / "services.png")
            hit("nav:lists")
            hit("go:cross")
            contains("Активные пересечения")
            contains("TCP · ")
            contains("UDP · ")
            assert not page.locator('[data-a="resolve"]').count()
            if output:
                page.screenshot(path=output / "intersections.png")
            hit("nav:home")
            contains("В сети")
            hit("go:theme")
            contains("Выбрать своё фото")
            for width, height in [
                (320, 690),
                (360, 740),
                (390, 844),
                (430, 900),
                (768, 980),
                (812, 375),
                (1120, 1000),
            ]:
                page.set_viewport_size(dict(width=width, height=height))
                for mode in range(3):
                    hit("theme:" + str(mode))
                    assert page.evaluate(
                        "document.documentElement.scrollWidth<=innerWidth+1"
                    )
            page.set_viewport_size(dict(width=390, height=844))
            hit("theme:1")
            png = page.locator("#header").screenshot()
            page.locator("#photo").set_input_files(
                {"name": "test.png", "mimeType": "image/png", "buffer": png}
            )
            page.wait_for_function(
                """document.querySelector('.wall').style.backgroundImage.includes('data:image/webp')"""
            )
            hit("saveTheme")
            contains("В сети")
            assert page.locator("#app").get_attribute("data-theme") == "light"
            hit("nav:keys")
            hit("tab:1")
            contains("Ключ № 2")
            hit("next")
            contains("Ключ № 29")
            hit("prev")
            page.get_by_text("Ключ № 2", exact=True).click()
            page.get_by_text("Применить ключ", exact=True).click()
            hit("yes")
            hit("execute")
            contains("В сети")
            assert fixture.writes == 1 and fixture.current["vless"] == fixture.keys[1]
            hit("nav:lists")
            hit("edit:0")
            page.fill("#editor", "draft.example")
            hit("nav:log")
            contains("без сохранения")
            hit("close")
            assert page.input_value("#editor") == "draft.example"
            hit("save")
            hit("yes")
            contains("разрешите действие")
            hit("execute")
            contains("Требуется подтверждение")
            hit("close")
            hit("nav:log")
            hit("yes")
            contains("Журнал")
            hit("nav:more")
            hit("go:diag")
            hit("newDiag")
            contains("От 1 до 3 прокси")
            hit("close")
            hit("nav:more")
            hit("go:access")
            hit("logout")
            hit("yes")
            contains("Сеанс завершён")
            assert not runtime.access.sessions
            assert not errors, errors
            print(
                "OK",
                len(paths),
                "requests",
                len(errors),
                "errors, no external requests",
            )
            page.unroute_all(behavior="ignoreErrors")
            page.goto("about:blank", wait_until="commit")
            page.close()
            br.close()
    finally:
        print("responses", paths[-8:], "errors", errors)
        srv.shutdown()
        srv.server_close()


if __name__ == "__main__":
    main()
