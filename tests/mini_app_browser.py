"""Browser test with an isolated local upstream and synthetic Telegram data."""

import http.client
from urllib.parse import urlencode, urlsplit
import os
import secrets
from playwright.sync_api import sync_playwright
from test_mini_app import stand, evidence


def main(output=None):
    srv = stand()
    runtime = srv.runtime
    fixture = runtime.api.b
    from service_routes import route_service_items
    from types import SimpleNamespace

    fixture.bot_polling = True
    fixture.keys.extend(secrets.token_hex(18) for _ in range(146))
    from app_version import APP_VERSION_COUNTER

    fixture.APP_VERSION_LABEL = APP_VERSION_COUNTER + " · стенд"
    fixture.keys[2] = "demo://hidden.example#Север%20%E2%9A%A1"
    fixture.keys[3] = "demo://hidden.example#Амстердам"
    fixture.keys[4] = "demo://hidden.example#Стокгольм"
    fixture.keys[0] = "demo://hidden.example#Финляндия"
    fixture.current["vless"] = fixture.keys[0]
    fixture._load_key_probe_cache = lambda: {
        fixture._hash_key(k): dict(
            ts=1797652145,
            tg_ok=None if i == 6 else i != 1,
            yt_ok=None if i == 6 else i % 2 == 0,
            yt_stability="unstable" if i == 5 else "",
            yt_score=91,
            custom={"meta": i % 2 == 0},
        )
        for i, k in enumerate(fixture.keys)
    }
    fixture._load_custom_checks = lambda: [dict(id="meta", label="Meta")]
    fixture._event_history_snapshot = lambda limit: [
        dict(
            action="key_switch_auto",
            details={"trigger": "telegram"},
            protocol="vless",
            source="telegram_auto_failover",
            service="telegram",
            ts=1797668460,
            key_hash=fixture._hash_key(fixture.keys[0])[:12],
        ),
        dict(
            action="key_switch",
            protocol="vless",
            source="web_pool_apply",
            ts=1797668360,
            key_hash=fixture._hash_key(fixture.keys[3])[:12],
            details={"reason": "manual install"},
        ),
        dict(
            action="web_command_start",
            source="web",
            service="restart_services",
            ts=1797666300,
        ),
        dict(
            action="service_route_apply",
            protocol="vless2",
            source="mini",
            service="youtube",
            ts=1797662200,
        ),
    ]
    fixture._telegram_call_learning_snapshot = lambda: dict(
        enabled=True, auto_enabled=True, paused=False, route_protocols=["vless"]
    )
    fixture._subscription_public_settings = lambda: {
        "vless": {"sources": [{"id": "demo", "key_count": 5}]}
    }
    fixture._dns_override_enabled = lambda: True
    routes = {"youtube": "vless2", "claude": "trojan", "deepseek": "vmess", "grok": ""}

    def move(service, target):
        routes[service] = target
        return dict(changed=True)

    ctx = fixture._web_action_context()
    fixture._web_action_context = lambda: dict(
        ctx, apply_service_route=move, custom_checks_enabled=True
    )
    fixture.current["vless2"] = "test"

    # Exercise every intent through the browser, including confirmation and the
    # operation worker. Only the device side effects are replaced with fixtures.
    fixture.files["vless.txt"] = (
        "# private note\ndemo.example\n*.docs.example\n192.0.2.0/24"
    )
    captured = []

    def apply_test(p, key, **kw):
        fixture.current[p] = key
        fixture.writes += 1
        return "ok"

    def save_test(name, content):
        fixture.files[name] = content
        return "ok"

    def fake(*args, **kwargs):
        return {}

    fixture._clear_pool = fixture._delete_pool_key = fake
    fixture._resume_cancelled_pool_probe = lambda source: (True, "")
    proxy_changes = []

    def switch_proxy(paused, source):
        assert source == "mini"
        proxy_changes.append(paused)
        return True, "ok"

    def state():
        mode = proxy_changes[-1] if proxy_changes else "normal"
        return dict(proxy_paused=mode!="normal", proxy_mode=mode, proxy_revision=str(len(proxy_changes)))
    fixture._client_proxy_state = state
    ctx["client_proxy_state"] = state
    fixture._client_proxy_paused = lambda: state()["proxy_paused"]
    ctx.update(set_client_proxy_paused=switch_proxy, client_proxy_paused=fixture._client_proxy_paused)
    fixture._pause_call_learning = fake
    ctx.update(
        start_web_command=lambda command: (True, ""),
        get_web_command_state=fixture._get_web_command_state,
        update_proxy=lambda proxy: (True, ""),
        proxy_mode_label=str,
        start_bot=fake,
        set_app_runtime_mode=lambda mode: (True, "", {}),
        probe_all_pool_keys_async=lambda **kw: (True, 5),
        pool_keys_for_proto=lambda proto: fixture.keys,
        probe_pool_keys_background=lambda *a, **kw: (True, 5),
        cancel_pool_probe=lambda: (True, ""),
        remove_pool_subscription=fake,
        refresh_pool_subscription=fake,
        add_custom_check=lambda **kw: ([], ""),
        delete_custom_check=fake,
        append_custom_checks_to_unblock_list=fake,
        normalize_unblock_route_name=str,
        unblock_route_for_key_type=str,
        save_unblock_list=save_test,
        apply_manual_key=apply_test,
        import_pool_subscription=lambda *args, **kw: captured.append(
            ("sub", kw["use_router_hwid"])
        )
        or dict(selected_added=1),
        import_keys_to_pools=lambda *args: captured.append(("keys", True))
        or dict(added_total=1),
        append_socialnet_list=fake,
        remove_socialnet_list=fake,
        apply_service_profile=fake,
        resolve_route_intersections=fake,
        move_route_list=lambda *a: dict(
            changed=True,
            entries=1,
            source_label="A",
            target_label="B",
            list_contents={},
        ),
        route_diagnostics_action=lambda action, data: dict(success=True, extra={}),
    )
    dispatched = set()
    perform = runtime.api.perform

    def counted(request):
        state = perform(request)
        if state in ("done", "accepted"):
            dispatched.add(request["op"])
        return state

    runtime.api.perform = counted
    original = runtime.api.prepare
    prepared = set()

    def traced(sid, request):
        result = original(sid, request)
        prepared.add(request["op"])
        return result

    runtime.api.prepare = traced
    fixture._route_tools_runtime = lambda: SimpleNamespace(
        service_items=route_service_items
    )
    def route_state(key):
        target = routes.get(key, "vless")
        own = [target] if target else []
        counts = {target: 20} if target else {}
        if key == "telegram":
            counts[target] = 18
        elif key == "youtube":
            counts["vless"] = 1
        elif key == "chatgpt_services":
            counts["vless2"] = 1
        elif key == "grok" and not target:
            counts = {"vless": 12, "vless2": 8}
            own = list(counts)
        return dict(
            complete_protocols=[p for p, n in counts.items() if n == 20],
            partial_protocols=[p for p, n in counts.items() if n < 20],
            specific_protocols=own,
            total=20,
            routes={p: {"matched": n} for p, n in counts.items()},
        )

    fixture._service_route_summary = lambda: {
        v["id"]: route_state(v["id"]) for v in route_service_items()
    }
    runtime.api.intersections = lambda signature, **kw: dict(
        files=0,
        shared=1,
        shared_rows=[dict(names=["shared.example"], routes=["vless", "vless2"])],
        file_rows=[],
        runtime=2,
        conflicts=2,
        truncated=False,
        overlaps=[
            {"routes": ["vless", "vless2"], "matches": 1, "traffic": "tcp",
             "samples": [{"address": "192.0.2.7", "id": "sample1"}]},
            {"routes": ["vless", "vless2"], "matches": 1, "traffic": "udp",
             "samples": [{"address": "192.0.2.7", "id": "sample2"}]},
        ],
    )
    chosen = []
    def choose(request):
        _, form = runtime.api.check(request)
        chosen.append((form["member"], form["target_protocol"][0]))
        return "done"
    runtime.api.apply_member = choose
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
        if any(
            v.encode() in data
            for v in [
                fixture.token,
                *fixture.keys,
                "private note",
                "synthetic-input",
                "demo-secret-part",
            ]
        ):
            errors.append("leak")
        route.fulfill(status=r.status, headers=dict(r.getheaders()), body=data)
        conn.close()

    try:
        with sync_playwright() as pw:
            br = pw.chromium.launch(channel=os.environ.get("MINI_BROWSER", "msedge") or None)
            context = br.new_context(viewport={"width": 390, "height": 844}, has_touch=True)
            page = context.new_page()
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
            original_launch = evidence(fixture.token)
            original_url = origin + "/#" + urlencode(dict(tgWebAppData=original_launch))
            page.goto(original_url)
            contains("В сети")
            assert "#" not in page.url

            # The native reload may reopen either the cleaned URL or the
            # original Telegram fragment. Neither may exchange it twice.
            sid, = runtime.access.sessions
            at = runtime.access.sessions[sid]["at"]
            before = len(paths)
            page.reload()
            contains("В сети")
            page.reload()
            contains("Работает")
            page.goto("about:blank")
            page.goto(original_url)
            contains("В сети")
            assert "#" not in page.url
            assert list(runtime.access.sessions) == [sid]
            assert runtime.access.sessions[sid]["at"] == at
            assert sum(p == "/mini/v1/overview" for p, _ in paths[before:]) >= 3
            assert not any(p == "/mini/v1/session" for p, _ in paths[before:])
            storage = page.evaluate("JSON.stringify([localStorage,sessionStorage,history.state])")
            assert original_launch not in storage and sid not in storage
            assert "auth_date" not in storage and "query_id" not in storage
            assert runtime.access.sessions[sid]["csrf"] not in page.evaluate("JSON.stringify(localStorage)")
            # A different tab sharing the browser cookie has no launch.
            other = context.new_page()
            other.route("**/*", gateway)
            other.goto(origin + "/")
            contains_launch = other.get_by_text("Откройте /mini", exact=False).first
            contains_launch.wait_for(timeout=4000)
            other.reload()
            contains_launch.wait_for(timeout=4000)
            other.close()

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

            def verify_map():
                for key, target in (("telegram", "Vless 1"), ("youtube", "Vless 2"),
                                    ("chatgpt_services", "Vless 1")):
                    row = page.locator(f'[data-a="route:{key}"]')
                    row.get_by_text(target, exact=True).wait_for()
                    assert "Частично" not in row.inner_text()
                    assert " из " not in row.inner_text()

            verify_map()
            hit("route:telegram")
            contains("18 из 20")
            assert "Частично" not in page.locator("#modal").inner_text()
            hit("close")
            if output:
                page.screenshot(path=output / "home.png")
            hit("route:chatgpt_services")
            page.locator("#modal[open]").wait_for()
            hit("close")
            hit("go:routes")
            contains("Chrome Remote Desktop")
            verify_icons(13)
            verify_map()
            page.locator('[data-a="route:grok"]').get_by_text("Частично", exact=True).wait_for()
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

            def verify_layout():
                for w in (320, 390, 768):
                    page.set_viewport_size(dict(width=w, height=844))
                    assert page.evaluate(
                        "['#view','#modal'].every(s=>{let v=document.querySelector(s);return v.scrollWidth<=v.clientWidth+1})"
                    )
                page.set_viewport_size(dict(width=390, height=844))

            def review(button, risk=False, alternative=False):
                hit(button)
                page.locator("#modal [data-a=yes]").wait_for()
                if risk:
                    assert "risk" in page.locator("#modal [data-a=yes]").get_attribute(
                        "class"
                    )
                hit("proxyAlt" if alternative else "yes")
                page.locator("#modal [data-a=execute]").wait_for()
                if risk:
                    assert "risk" in page.locator(
                        "#modal [data-a=execute]"
                    ).get_attribute("class")
                assert "домашней панели" not in page.locator("#modal").inner_text()
                if button == "remove":
                    hit("execute")
                    contains("заглавными буквами")
                    page.fill("#confirmWord", "УДАЛИТЬ")
                with page.expect_response(
                    lambda r: r.url.endswith("/actions") and r.status == 200
                ):
                    hit("execute")
                page.wait_for_function(
                    """()=>/Изменения применены|Запрос принят|Список сохранён/.test(document.querySelector('#notice').textContent)""",
                    timeout=12000,
                )
                assert not page.locator("#modal[open]").count()

            for service in route_service_items():
                hit("route:" + service["id"])
                page.locator("#target").wait_for()
                hit("close")
            hit("route:grok")
            contains("Адреса сервиса в нескольких списках")
            assert page.input_value("#target") == "0"
            hit("assign:grok")
            contains("Выберите протокол назначения")
            hit("close")
            hit("route:youtube")
            contains("Только общие адреса")
            assert "Частично" not in page.locator("#modal").inner_text()
            assert page.input_value("#target") == "2"
            if output:
                page.screenshot(path=output / "select.png")
            page.select_option("#target", "4")
            hit("assign:youtube")
            contains("YouTube → Trojan")
            hit("yes")
            hit("execute")
            page.locator('[data-a="route:youtube"]').get_by_text("Trojan").wait_for(
                timeout=11000
            )
            assert routes["youtube"] == "trojan"
            hit("profile")
            review("preset:0")
            hit("nav:lists")
            hit("go:cross")
            contains("Активные пересечения")
            contains("TCP · ")
            contains("UDP · ")
            assert not page.locator('[data-a="resolve"]').count()
            if output:
                page.screenshot(path=output / "intersections.png")
            hit("overlapFiles")
            contains("В файлах конфликтов нет")
            hit("close")
            hit("overlapShared")
            contains("shared.example")
            hit("close")
            hit("overlapLive")
            page.locator('#modal [data-a="ipGroup:0"]').click()
            contains("192.0.2.7")
            if output:
                page.screenshot(path=output / "overlap-detail.png")
            hit("ipChoice:0:0")
            contains("Оставить как есть")
            if output:
                page.screenshot(path=output / "choice.png")
            hit("close")
            assert chosen == []
            hit("reload")
            contains("Активные пересечения")
            hit("ipGroup:0")
            hit("ipChoice:0:0")
            review("keepIp:0:0:1", True)
            assert chosen == [(("192.0.2.7", ["vless", "vless2"], "tcp"), "vless2")]
            hit("nav:home")
            contains("В сети")
            fixture._get_pool_probe_progress = lambda: dict(
                running=True, checked=3, total=12
            )
            hit("nav:home")
            review("stopProbe")
            fixture._get_pool_probe_progress = lambda: dict(
                running=False, checked=3, total=12
            )
            fixture._has_pool_probe_resume_payload = lambda: True
            hit("nav:home")
            review("resume")
            fixture._has_pool_probe_resume_payload = lambda: False
            fixture._get_pool_probe_progress = lambda: {}
            hit("nav:home")
            contains("Выключить прокси")
            verify_layout()
            review("toggleProxy", True)
            contains("Включить прокси")
            verify_layout()
            review("toggleProxy")
            contains("Выключить прокси")
            review("toggleProxy", alternative=True)
            contains("Только Telegram")
            verify_layout()
            review("toggleProxy")
            contains("Выключить прокси")
            assert proxy_changes == ["off","normal","telegram_only","normal"]
            contains("В сети")
            hit("nav:keys")
            hit("tab:1")
            contains("Стокгольм")
            cards = page.locator(".keyItem")
            assert cards.count() == len(fixture.keys) == 175
            assert cards.first.get_by_role("img", name="Telegram · Работает").count() == 1
            assert "Telegram" not in cards.first.inner_text()
            def verify_base_icons():
                assert cards.evaluate_all(
                    """rows=>rows.length>0&&rows.every(r=>
                    [...r.querySelectorAll('.probe img')].slice(0,2)
                    .map(img=>img.getAttribute('src')).join(',')==='/icons/telegram.png,/icons/youtube.png')"""
                )

            verify_base_icons()
            assert cards.first.get_by_role("img", name="YouTube · Работает").count() == 1
            assert cards.first.locator(".probe").count() == 3
            assert cards.nth(1).locator(".probe").count() == 2
            assert cards.nth(1).locator(".probeMark.fail").count() == 2
            assert cards.nth(5).locator(".probeMark.warn").count() == 1
            assert cards.nth(6).locator(".probeMark.unknown").count() == 2
            page.select_option("#filter", "2")
            assert page.get_by_text("Амстердам", exact=True).count() == 1
            page.select_option("#filter", "3")
            assert cards.count() == 2  # Pinned current key and one untested key.
            page.select_option("#filter", "0")
            assert cards.count() == 175
            original_snapshot = fixture._key_pools_read_snapshot
            fixture._key_pools_read_snapshot = lambda active: {
                proto: fixture.keys[:4] for proto in ("vless2", "vmess", "trojan")
            }
            for pos in (1, 2, 3):
                hit(f"proto:{pos}")
                contains("Амстердам")
                verify_base_icons()
            fixture._key_pools_read_snapshot = original_snapshot
            hit("proto:0")
            contains("Ключ № 175")
            assert not page.locator('[data-a="next"],[data-a="prev"]').count()
            cards.last.click()
            contains("Доступность")
            page.locator("#dialog-title").click()
            assert page.locator("#modal[open]").count()
            page.touchscreen.tap(10, 5)
            page.locator("#modal[open]").wait_for(state="hidden")
            cards.nth(1).click()
            contains("Нет ответа")
            for label in ("Telegram", "YouTube"):
                assert page.locator("#modal").get_by_text(label, exact=True).count() == 1
            page.locator("#modal").get_by_text("Качество YouTube", exact=True).wait_for()
            page.mouse.click(10, 5)
            page.locator("#modal[open]").wait_for(state="hidden")
            assert "частично" not in page.locator(".keyItem").first.inner_text().lower()
            verify_layout()
            if output:
                page.screenshot(path=output / "keys.png")
            page.fill("#query", "Север")
            contains("Найдено · 1")
            page.get_by_text("Север ⚡", exact=True).click()
            contains("Доступность")
            verify_layout()
            if output:
                page.screenshot(path=output / "key.png")
            review(
                page.locator('#modal [data-a^="delete:"]').get_attribute("data-a"), True
            )
            page.fill("#query", "")
            contains("Стокгольм")
            page.select_option("#sort", "4")
            contains("Стокгольм")
            page.select_option("#filter", "0")
            contains("Стокгольм")
            review("clear", True)
            review("probe")
            hit("nav:keys")
            review("all")
            hit("nav:keys")
            hit("go:checks")
            review("checkDelete:0", True)
            review("checksList")
            hit("checkAdd")
            page.select_option("#preset", "1")
            review("checkSave")
            hit("back")
            hit("tab:2")
            review("renew:0")
            review("unsubscribe:0", True)
            hit("tab:0")
            hit("local")
            page.fill("#entry", "vless://synthetic-input@demo.example")
            review("enterKey", True)
            assert "synthetic-input" in fixture.current["vless"]
            hit("import")
            hit("inputKeys")
            page.fill("#entry", "vless://synthetic-input@second.example")
            review("enterPool")
            hit("tab:2")
            hit("import")
            page.fill("#entry", "https://example.org/demo-secret-part?source=test")
            page.fill("#subName", "Тестовый источник")
            review("enterSub")
            assert captured == [("keys", True), ("sub", False)]
            assert page.evaluate(
                "!JSON.stringify(localStorage).includes('synthetic-input')"
            )
            hit("tab:0")
            for ix in range(6):
                hit("proto:" + str(ix))
                page.locator(
                    '[data-a="proto:' + str(ix) + '"][aria-pressed=true]'
                ).wait_for()
            hit("proto:0")
            hit("nav:log")
            contains("Автосмена ключа")
            contains("недоступность Telegram")
            verify_layout()
            if output:
                page.screenshot(path=output / "journal.png")
            page.select_option("#source", "4")
            assert page.locator("article.event").count() == 1
            page.select_option("#source", "0")
            page.select_option("#kind", "2")
            assert page.locator("article.event").count() == 1
            hit("go:health")
            contains("Службы")
            hit("go:calls")
            review("toggleCalls")
            hit("back")
            hit("go:bot")
            review("start")
            hit("proxy")
            review("proxySet:1")
            hit("nav:more")
            contains("Настройки")
            order = page.locator('#view [data-a^="go:"]').evaluate_all(
                "items => items.map(el => el.dataset.a)"
            )
            assert order == [
                "go:theme", "go:mode", "go:bot", "go:checks", "go:access",
                "go:calls", "go:diag", "go:health",
            ], order
            verify_layout()
            if output:
                page.screenshot(path=output / "more.png")
            hit("go:calls")
            contains("Приостановить обучение")
            if output:
                page.screenshot(path=output / "calls.png")
            assert page.locator('[data-a="nav:more"][aria-current="page"]').count() == 1
            hit("back")
            hit("go:checks")
            contains("Правила для пула ключей")
            hit("back")
            hit("go:mode")
            review("mode:0", True)
            hit("nav:home")
            contains("В сети")
            assert not page.get_by_text("Быстрый запуск", exact=True).count()
            assert not page.locator('[data-a="go:diag"]').count()
            assert page.locator('[data-a="go:commands"]').count() == 1
            if output:
                page.locator('[data-a="go:commands"]').scroll_into_view_if_needed()
                page.screenshot(path=output / "quick.png")
            hit("go:commands")
            contains("Перезагрузить роутер")
            assert page.locator('[data-a="nav:home"][aria-current="page"]').count() == 1
            assert page.locator("button.line.danger").count() == 3
            verify_layout()
            if output:
                page.screenshot(path=output / "commands.png")
            for ix in (0, 1, 2, 4, 5):
                review("cmd:" + str(ix), ix in (4, 5))
                hit("nav:home")
                hit("go:commands")
            review("remove", True)
            fixture._dns_override_enabled = lambda: False
            hit("nav:home")
            hit("go:commands")
            review("cmd:3")
            hit("nav:lists")
            hit("go:move")
            review("move", True)
            intersect = runtime.api.intersections
            runtime.api.intersections = lambda signature, **kw: dict(
                intersect(signature), files=2, conflicts=4
            )
            hit("nav:lists")
            hit("go:cross")
            review("resolve")
            runtime.api.intersections = intersect
            hit("nav:lists")
            hit("edit:0")
            fixture.files["vless-2.txt"] = "".join(
                f"demo-{i}.example\n" for i in range(2400)
            )
            hit("nav:lists")
            hit("edit:1")
            hit("listNext")
            page.locator("[data-a=listPrev]").wait_for()
            hit("listPrev")
            page.locator("[data-a=listNext]").wait_for()
            assert "demo-0.example" in page.input_value("#editor")
            hit("nav:lists")
            hit("edit:0")
            hit("addSet")
            review("append:telegram")
            hit("dropSet")
            review("removeSet:telegram", True)
            hit("nav:home")
            contains("В сети")
            hit("go:theme")
            contains("Выбрать своё фото")
            hit("example")
            hit("removePhoto")
            hit("jumpInk")
            page.select_option("#role", "2")
            page.fill("#hex", "#bbedff")
            hit("resetRole")
            hit("resetPalette")
            hit("jumpBg")
            hit("resetSliders")
            hit("resetTheme")
            hit("cancelTheme")
            hit("go:theme")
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
            contains("Ключ № 175")
            page.get_by_text("Ключ № 2", exact=True).click()
            page.get_by_text("Применить ключ", exact=True).click()
            hit("yes")
            hit("execute")
            contains("В сети")
            assert fixture.writes == 2 and fixture.current["vless"] == fixture.keys[1]
            notice = page.locator("#notice")
            assert "Изменения применены" in notice.inner_text()
            page.locator("#notice:empty").wait_for(state="attached")
            assert not page.get_by_text("Последняя команда Mini App").count()
            hit("reload")
            contains("В сети")
            assert not page.get_by_text("Изменения применены").count()
            hit("nav:lists")
            hit("edit:0")
            assert "# private" not in page.input_value("#editor")
            if output:
                page.screenshot(path=output / "editor.png")
            page.fill("#editor", "draft.example")
            hit("nav:log")
            contains("без сохранения")
            hit("close")
            assert page.input_value("#editor") == "draft.example"
            hit("save")
            hit("yes")
            contains("Подтверждение действует")
            if output:
                page.screenshot(path=output / "confirm.png")
            with page.expect_response(
                lambda r: r.url.endswith("/dismiss") and r.status == 200
            ):
                hit("close")
            assert "draft.example" not in fixture.files["vless.txt"]
            review("save")
            assert (
                "draft.example" in fixture.files["vless.txt"]
                and "# private note" in fixture.files["vless.txt"]
            )
            assert page.input_value("#editor") == "draft.example"
            hit("nav:log")
            contains("Журнал")
            hit("nav:more")
            hit("go:diag")
            hit("newDiag")
            contains("От 1 до 3 прокси")
            page.fill("#label", "Сравнение")
            page.fill("#url", "https://example.org/")
            review("saveDiag")
            profile = dict(
                id="0123456789ab",
                url="https://example.org/",
                destination="example.org",
                device="router",
                wan="WAN",
                label="Тест",
                protocols=["vless"],
                direct_allowed=False,
            )
            job = dict(running=False)
            fixture._route_diagnostics = lambda: SimpleNamespace(
                payload=lambda: dict(
                    profiles=[profile],
                    revision=1,
                    generation=1,
                    diagnostics=dict(job=job),
                    wans=["WAN"],
                ),
                store=SimpleNamespace(snapshot=lambda: dict(profiles=[profile])),
            )
            hit("nav:more")
            hit("go:diag")
            review("run:0")
            review("dropDiag:0", True)
            job["running"] = True
            hit("nav:more")
            hit("go:diag")
            review("cancelDiag")
            from bk_mini.bridge import ACTIONS

            assert prepared == set(ACTIONS), set(ACTIONS) - prepared
            assert dispatched == set(ACTIONS), set(ACTIONS) - dispatched
            runtime.api.cfg["write"] = False
            hit("nav:home")
            contains("В сети")
            hit("go:routes")
            hit("route:youtube")
            assert not page.locator("#target").count()
            hit("close")
            hit("nav:home")
            hit("go:commands")
            assert page.locator('[data-a="cmd:5"]').is_disabled()
            print("prepared", len(prepared), sorted(prepared))
            hit("nav:more")
            hit("go:access")
            if output:
                page.screenshot(path=output / "access.png")
            hit("shortcut")
            contains("Ярлык недоступен")
            hit("close")
            page.evaluate("""() => {
                window.sent = []
                window.TelegramWebviewProxy = {postEvent:(...args)=>window.sent.push(args)}
            }""")
            hit("shortcut")
            assert page.evaluate("window.sent") == [["web_app_add_to_home_screen", "null"]]
            hit("revoke")
            hit("yes")
            contains("Открытые сеансы")
            hit("logout")
            hit("yes")
            contains("Сеанс завершён")
            assert not runtime.access.sessions
            page.reload()
            contains("Откройте /mini")

            def sign_in():
                page.goto("about:blank")
                page.goto(origin + "/#" + urlencode(dict(tgWebAppData=evidence(fixture.token))))
                contains("В сети")

            sign_in()
            runtime.access.revoke()
            page.reload()
            contains("Сеанс завершён")
            assert not runtime.access.sessions
            sign_in()
            with runtime.access.lock:
                next(iter(runtime.access.sessions.values()))["last"] -= 601
            page.reload()
            contains("Сеанс завершён")
            assert not runtime.access.sessions
            sign_in()
            page.goto("about:blank")
            page.goto(origin + "/#" + urlencode(dict(tgWebAppData=evidence(fixture.token, uid=43))))
            contains("Откройте /mini")
            page.reload()
            contains("Откройте /mini")
            assert not page.get_by_text("В сети", exact=False).count()
            runtime.access.revoke()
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
