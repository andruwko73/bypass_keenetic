"""Offline integration tests. No user configuration or Telegram connection required."""

import hashlib
import hmac
import json
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace
from urllib.parse import urlencode
import secrets

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "app"), str(ROOT / "extras")]
from bk_mini.access import Access, Refusal, launch
from bk_mini.bridge import Bridge, list_safe
from bk_mini.server import Upstream, Handler
import web_post_actions
import key_pool_web


def evidence(token, uid=42, now=None, **extra):
    fields = dict(
        auth_date=str(int(time.time() if now is None else now)),
        user=json.dumps({"id": uid}),
        query_id=secrets.token_hex(10),
        **extra,
    )
    message = "\n".join(k + "=" + fields[k] for k in sorted(fields))
    key = hmac.digest(b"WebAppData", token.encode(), "sha256")
    return urlencode(
        dict(fields, hash=hmac.new(key, message.encode(), hashlib.sha256).hexdigest())
    )


class Fixture:
    STATIC_DIR = ROOT / "app" / "static"
    APP_VERSION_LABEL = "test"
    bot_ready = True
    bot_polling = False
    mode = "advanced"
    proxy_mode = "vless"

    def __init__(self):
        self.token = secrets.token_hex(16)
        self.mutation_gate = threading.RLock()
        self.keys = [secrets.token_hex(18) for _ in range(29)]
        self.current = {"vless": self.keys[0]}
        self.writes = 0
        self.files = {"vless.txt": "demo.example"}

    def _load_key_pools(self):
        return {"vless": self.keys}

    def _key_pools_read_snapshot(self, active):
        return self._load_key_pools()

    def _app_mode_telegram_enabled(self):
        return self.mode != "web_only"

    def _load_app_runtime_mode(self):
        return self.mode

    def _load_current_keys(self):
        return self.current.copy()

    def _get_web_command_state(self):
        return {}

    def _get_pool_probe_progress(self):
        return {}

    def _has_pool_probe_resume_payload(self):
        return False

    def _update_maintenance_active(self):
        return False

    def _router_health_snapshot(self, **kw):
        return {
            "memory_state": "economy",
            "memory_guard_active": True,
            "memory_slow_available_kb": 160000,
            "total_kb": 512000,
            "used_kb": 302000,
            "available_kb": 210000,
            "cpu_percent": 11,
            "flash_free_kb": 36000,
            "flash_total_kb": 100000,
            "note": self.token,
        }

    def _hash_key(self, k):
        return hashlib.sha256(k.encode()).hexdigest()

    def _service_route_summary(self):
        return {"telegram": dict(complete_protocols=["vless"])}

    def _sanitize_light_service_route_states(self, v):
        return v

    def _route_tools_runtime(self):
        return SimpleNamespace(
            service_items=lambda: [
                {"id": "telegram", "label": "Telegram", "url": self.token}
            ]
        )

    def _unblock_list_path(self, name):
        return str(ROOT / "tests" / "nonexistent" / name)

    def _load_key_probe_cache(self):
        return {self._hash_key(self.keys[0]): dict(tg_ok=True, ts=1)}

    def _key_pool_web(self):
        return key_pool_web

    def _load_custom_checks(self):
        return [{"id": self.token, "label": self.token}]

    def _web_unblock_list_payload(self, name):
        return {"content": self.files.get(name, "")}

    def _record_event(self, **kw):
        pass

    def _event_history_snapshot(self, limit):
        return [dict(action="key_switch", source="web", message=self.token)]

    def _dns_override_enabled(self):
        return False

    def _telegram_call_learning_snapshot(self):
        return {"enabled": True}

    def _subscription_public_settings(self):
        return {"vless": {"sources": [dict(id=self.token, name=self.token)]}}

    def _route_diagnostics(self):
        return SimpleNamespace(
            payload=lambda: dict(
                profiles=[], generation=1, revision=1, diagnostics={}, wans=["WAN"]
            )
        )

    def _web_post_actions(self):
        return web_post_actions

    def _web_action_context(self):
        def apply(p, key, **kw):
            self.current[p] = key
            self.writes += 1
            return self.token

        return dict(
            load_key_pools=self._load_key_pools,
            hash_key=self._hash_key,
            apply_manual_key=apply,
            pool_actions_enabled=True,
            invalidate_web_status_cache=lambda: None,
            invalidate_key_status_cache=lambda: None,
        )


def fixture():
    bot = Fixture()
    auth = Access(bot.token, 42)
    auth.earliest = int(time.time()) - 1
    return bot, auth, Bridge(bot, auth, dict(write=True))


def stand():
    b, a, bridge = fixture()
    cfg = dict(origin="https://mini.example", write=True, enabled=True)
    runtime = SimpleNamespace(
        api=bridge,
        access=a,
        config=cfg,
        available=bridge.enabled,
        read_lock=threading.Lock(),
    )
    srv = Upstream(("127.0.0.1", 0), Handler, max_request_threads=3)
    srv.runtime = runtime
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


@pytest.mark.parametrize(
    "kind",
    [
        "missing",
        "wrong",
        "foreign",
        "old",
        "future",
        "dup",
        "wrong_user",
        "before_restart",
    ],
)
def test_refuse(kind):
    token = secrets.token_hex(12)
    raw = evidence(
        token,
        43 if kind == "wrong_user" else 42,
        now={"old": 879, "future": 1031}.get(kind, 1000),
    )
    if kind == "wrong":
        raw = raw[:-1] + ("1" if raw[-1] != "1" else "0")
    if kind == "dup":
        raw += "&user=1"
    if kind == "missing":
        raw = ""
    with pytest.raises(Refusal):
        launch(
            raw,
            "other" if kind == "foreign" else token,
            42,
            1000,
            1001 if kind == "before_restart" else 0,
        )


def test_owner_status_requires_live_local_mini_app():
    from bk_mini.server import Runtime
    service = Runtime.__new__(Runtime)
    service.access = SimpleNamespace(owner=42)
    service.available = lambda: True
    service.httpd = SimpleNamespace(fileno=lambda: 19)
    service.server_thread = SimpleNamespace(is_alive=lambda: True)
    assert service.running_for_owner()
    service.access.owner = 0
    assert not service.running_for_owner()
    service.access.owner = 42
    service.available = lambda: False
    assert not service.running_for_owner()
    service.available = lambda: True
    service.server_thread.is_alive = lambda: False
    assert not service.running_for_owner()
    service.server_thread.is_alive = lambda: True
    service.httpd.fileno = lambda: -1
    assert not service.running_for_owner()
    service.httpd = None
    assert not service.running_for_owner()


def test_session_limits():
    t = [1000]
    a = Access("unit", 42, clock=lambda: t[0], tick=lambda: t[0])
    raw = evidence(a.token, now=1000)
    sid, csrf = a.exchange(raw)
    a.authenticate(sid, csrf)
    with pytest.raises(Refusal):
        a.exchange(raw)
    with pytest.raises(Refusal):
        a.authenticate(sid, "bad")
    t[0] += 600
    with pytest.raises(Refusal):
        a.authenticate(sid, csrf)
    for _ in range(6):
        a.exchange(evidence(a.token, now=t[0]))
    assert len(a.sessions) == 4
    a.revoke()
    assert not a.sessions


@pytest.mark.parametrize(
    "view",
    "overview pools checks subscriptions list journal health calls operations diagnostics commands".split(),
)
def test_public_projection(view):
    b, a, bridge = fixture()
    result = bridge.snapshot(view, dict(list_name="vless.txt"))
    encoded = json.dumps(result)
    assert len(encoded) < 16384
    assert not any(value in encoded for value in [b.token, *b.keys])
    if view == "pools":
        assert len(result["rows"]) == 25


def test_full_pool_bounded_batches_keep_order_and_private_keys():
    b, _, api = fixture()
    b.keys.extend(secrets.token_hex(18) for _ in range(260))
    query = {"batch": "1", "type": "vless", "sort": "original"}
    ids = []
    sequences = set()
    while len(ids) < len(b.keys) - 1:
        page = api.snapshot("pools", dict(query, offset=str(len(ids))))
        sequences.add(page["sequence"])
        assert page["current"]["index"] == 1
        assert 0 < len(page["rows"]) <= 128
        raw = json.dumps(page, ensure_ascii=False, separators=(",", ":"))
        assert len(raw.encode()) <= 65536
        assert not any(key in raw for key in b.keys)
        ids.extend(row["index"] for row in page["rows"])
    assert ids == list(range(2, len(b.keys) + 1))
    assert len(sequences) == 1
    b.keys.reverse()
    assert api.snapshot("pools", query)["sequence"] not in sequences
    assert api.snapshot("pools", dict(query, q="no match"))["rows"] == []


def apply_request(api):
    pool = api.snapshot("pools", {})
    return dict(
        op="pool_apply",
        revision=pool["revision"],
        args=dict(type="vless", key_id=pool["rows"][0]["id"]),
    )


def test_idempotent_manual_application():
    b, a, api = fixture()
    sid, _ = a.exchange(evidence(b.token))
    req = apply_request(api)
    ident = api.prepare(sid, req)["id"]
    for _ in range(3):
        a.execute(sid, ident, api.perform)
    for _ in range(50):
        if not a.busy:
            break
        time.sleep(0.02)
    assert a.state(sid, ident)["state"] == "done"
    assert b.current["vless"] == b.keys[1] and b.writes == 1
    with pytest.raises(Refusal):
        api.check(req)


def test_mismatch_and_access():
    b, a, api = fixture()
    req = apply_request(api)
    b.keys.reverse()
    with pytest.raises(Refusal):
        api.perform(req)
    b.mode = "simple"
    with pytest.raises(Refusal):
        api.snapshot("pools", {})
    b.mode = "web_only"
    with pytest.raises(Refusal):
        api.snapshot("overview", {})
    b.mode = "advanced"
    api.cfg["write"] = False
    with pytest.raises(Refusal):
        api.perform(req)
    assert not b.writes


def test_owner_confirms_without_lan():
    b, a, api = fixture()
    sid, _ = a.exchange(evidence(b.token))
    req = dict(
        op="command",
        revision=api.snapshot("commands", {})["revision"],
        args={"command": "reboot"},
    )
    confirmation = api.prepare(sid, req)
    k = confirmation["id"]
    assert "confirmation" not in a.state(sid, k)
    submitted = []

    def record(item):
        submitted.append(item["args"]["command"])
        return "accepted"

    with pytest.raises(Refusal):
        a.execute(sid, k, record)
    with pytest.raises(Refusal):
        a.execute(sid, k, record, confirmation="invented")
    assert not submitted
    a.execute(sid, k, record, confirmation=confirmation["confirmation"])
    for _ in range(100):
        if a.state(sid, k)["state"] == "accepted":
            break
        time.sleep(0.01)
    assert (
        a.execute(sid, k, record, confirmation=confirmation["confirmation"])["state"]
        == "accepted"
    )
    assert submitted == ["reboot"]
    req["args"]["command"] = "remove"
    remove = api.prepare(sid, req)
    with pytest.raises(Refusal):
        a.execute(
            sid,
            remove["id"],
            record,
            confirmation=confirmation["confirmation"],
            word="УДАЛИТЬ",
        )
    with pytest.raises(Refusal):
        a.execute(sid, remove["id"], record, confirmation=remove["confirmation"])
    assert submitted == ["reboot"]
    a.revoke()
    with pytest.raises(Refusal):
        a.state(sid, k)
    assert not list_safe("https://secret.example")
    assert not list_safe("x" * 34000)
    assert list_safe("domain.example\n203.0.113.1")


def test_optional_archive(tmp_path):
    import tarfile
    from mini_package import build

    path = tmp_path / "mini.tgz"
    build(path)
    with tarfile.open(path) as archive:
        names = set(archive.getnames())
        assert names == {
            "bk_mini/" + s
            for s in (
                "index.html.gz",
                "mini.js.gz",
                "mini.css.gz",
                "__init__.py",
                "server.py",
                "access.py",
                "bridge.py",
            )
        }
        assert sum(i.size for i in archive.getmembers()) < 150 * 1024
        assert all(i.mode == 0o600 for i in archive.getmembers())


def test_pause_does_not_start_new_queue():
    bot, auth, api = fixture()
    bot._has_pool_probe_resume_payload = lambda: True
    bot._resume_cancelled_pool_probe = lambda reason: (True, 5)
    view = api.snapshot("operations", {})
    assert view["paused"]
    action = dict(op="pool_resume", args={}, revision=view["revision"])
    assert api.perform(action) == "accepted"
    bot._has_pool_probe_resume_payload = lambda: False
    with pytest.raises(Refusal):
        api.perform(action)


def test_revoke_and_pair(monkeypatch):
    from bk_mini.server import Runtime

    runtime = Runtime.__new__(Runtime)
    runtime.config = dict(owner=0, write=False, enabled=True)
    runtime.access = Access("example", 0)
    runtime.pairing = {}
    runtime.httpd = object()
    runtime.available = lambda: True
    deliveries = []
    runtime.b = SimpleNamespace(
        bot=SimpleNamespace(send_message=lambda *a, **kw: deliveries.append(kw))
    )
    handler = SimpleNamespace(
        connection=SimpleNamespace(getsockname=lambda: ("192.168.1.1", 8080)),
        headers={"Host": "192.168.1.1:8080", "Origin": "http://192.168.1.1:8080"},
        client_address=("192.168.1.3", 42121),
        _get_or_create_csrf_token=lambda: "stub",
        _request_is_allowed=lambda: True,
        web_auth_token_getter=lambda: True,
        _send_html=lambda html, status=200: status,
    )

    def update(**kw):
        runtime.config.update(kw)
        runtime.access.owner = runtime.config["owner"]
        runtime.access.revoke()
        runtime.pairing.clear()

    monkeypatch.setattr(runtime, "update", update)
    msg = SimpleNamespace(
        chat=SimpleNamespace(type="group", id=42), from_user=SimpleNamespace(id=42)
    )
    runtime.telegram(msg, True)
    assert not runtime.pairing
    msg.chat.type = "private"
    runtime.telegram(msg, True)
    assert deliveries == [dict(protect_content=True)]
    form = {"op": ["pair"], "code": [runtime.pairing["code"]]}
    handler.headers["X-Forwarded-For"] = "192.168.1.3"
    assert runtime.admin(handler, form) == 403
    handler.headers.pop("X-Forwarded-For")
    assert not runtime.access.owner
    runtime.admin(handler, form)
    assert runtime.access.owner == 42 and not runtime.config["write"]
    runtime.access.earliest = 0
    sid, _ = runtime.access.exchange(evidence("example"))
    runtime.admin(handler, {"op": ["write"]})
    assert runtime.config["write"] and sid not in runtime.access.sessions
    before = runtime.access.preferences()
    runtime.admin(handler, {"op": ["forget"]})
    assert not runtime.access.owner and not runtime.config["write"]
    assert runtime.access.preferences() != before


def test_no_private_address_in_form():
    from bk_mini.bridge import address

    assert address("https://one.example/")
    for s in [
        "https://localhost",
        "http://one.example",
        "https://127.0.0.1",
        "https://printer.local",
        "https://127.1",
        "https://example.org?secret=1",
    ]:
        assert not address(s)


def test_local_read_budget():
    _, _, api = fixture()
    sizes = {}
    for view in ("overview", "pools"):
        timings = []
        for i in range(32):
            start = time.perf_counter()
            size = len(json.dumps(api.snapshot(view, {})).encode())
            timings.append((time.perf_counter() - start) * 1000)
        sizes[view] = (size, round(sorted(timings[2:])[28], 3))
    print("isolated bytes/p95 ms", sizes)
    assert sizes["overview"][0] <= 16384 and sizes["pools"][0] <= 65536


@pytest.mark.parametrize(
    "host,source,claimed,status",
    [
        ("mini.example", "https://mini.example", None, 200),
        ("mini.example", None, "https://mini.example", 403),
        ("127.0.0.1", None, None, 403),
        ("127.0.0.1", None, "https://other.example", 403),
        ("127.0.0.1", "https://other.example", "https://mini.example", 403),
        ("127.0.0.1", None, "https://mini.example", 200),
        ("other.example", "https://mini.example", "https://mini.example", 403),
    ],
)
def test_keendns_origin(host, source, claimed, status):
    import http.client

    srv = stand()
    try:
        headers = {"Host": host, "Content-Type": "application/json", "X-BK": "1"}
        if claimed:
            headers["X-BK-Origin"] = claimed
        if source:
            headers["Origin"] = source
        conn = http.client.HTTPConnection("127.0.0.1", srv.server_port, timeout=6)
        raw = evidence(srv.runtime.api.b.token)
        # Reject a mismatched origin before reading even a valid launch body.
        payload = json.dumps(dict(initData=raw))
        conn.putrequest("POST", "/mini/v1/session", skip_host=True)
        for key, value in headers.items():
            conn.putheader(key, value)
        conn.putheader("Content-Length", str(len(payload)))
        conn.endheaders()
        if status == 200:
            conn.send(payload.encode())
        r = conn.getresponse()
        assert r.status == status
        assert not r.getheader("Access-Control-Allow-Origin")
        assert bool(r.getheader("Set-Cookie")) == (status == 200)
        r.read()
        conn.close()
    finally:
        srv.shutdown()
        srv.server_close()


@pytest.mark.parametrize(
    "state,block",
    [("normal", False), ("economy", False), ("warning", True), ("danger", True)],
)
def test_background_guard_is_not_a_write_ban(state, block):
    b, a, api = fixture()
    b._router_health_snapshot = lambda **kw: dict(
        memory_state=state,
        memory_guard_active=state != "normal",
        available_kb=172640,
        memory_slow_available_kb=160000,
    )
    snap = api.health()
    assert snap["pressure"] is block and snap["background_rss"] == (state == "economy")
    if block:
        with pytest.raises(Refusal) as error:
            api.check(apply_request(api))
        assert error.value.code == "memory"
    else:
        assert api.check(apply_request(api))[0] == "W"


def test_live_memory_before_write():
    b, a, api = fixture()
    b.router_health = SimpleNamespace(
        memory_limits={
            "pause_available_kb": 125000,
            "slow_available_kb": 160000,
            "watchdog_soft_bot_rss_kb": 120000,
        }
    )
    b._process_rss_kb = lambda: 80940
    b._available_memory_kb = lambda: 90000
    with pytest.raises(Refusal):
        api.check_memory()
    b._available_memory_kb = lambda: 152684
    api.check_memory()
    b._process_rss_kb = lambda: 130000
    with pytest.raises(Refusal):
        api.check_memory()


def test_route_icons_from_application_catalog():
    from service_routes import route_service_items

    b, a, api = fixture()
    b._route_tools_runtime = lambda: SimpleNamespace(service_items=route_service_items)
    assert len(api.catalog()) >= 13
    for v in api.catalog():
        assert (
            v["icon"]
            and (b.STATIC_DIR / "service-icons" / (v["icon"] + ".png")).is_file()
        )
    assert [v["id"] for v in api.routes(False)["items"]] == [
        "telegram",
        "youtube",
        "chatgpt_services",
    ]


@pytest.mark.parametrize("kind,target", [("tcp", "vless2"), ("udp", "vless")])
def test_owner_selects_one_live_host_only(monkeypatch, tmp_path, kind, target):
    import bk_mini.bridge as bridge
    import route_intersections as ri

    b, _, api = fixture()
    member = "192.0.2.7"
    sets = {name: {member} for name in (
        "unblockvless", "unblockvless2", "unblockvlessudp", "unblockvless2udp"
    )}
    sets.update(unblockvlesspriority=set(), unblockvless2priority=set())
    calls = []

    def kernel(cmd, **kw):
        if cmd == ["ipset", "save"]:
            return SimpleNamespace(returncode=0, stdout="".join(
                f"create {k} hash:ip\n" + "".join(f"add {k} {v}\n" for v in values)
                for k, values in sets.items()
            ))
        assert cmd[:2] == ["ipset", "del"]
        calls.append(cmd[2:])
        sets[cmd[2]].remove(cmd[3])
        return SimpleNamespace(returncode=0)

    monkeypatch.setattr(bridge, "DEDUPE_LOCK", str(tmp_path / "lock"))
    monkeypatch.setattr(bridge.subprocess, "run", kernel)
    monkeypatch.setattr(ri, "analyze_route_intersections", lambda **kw: dict(
        file_count=0, allowed_shared_count=1, allowed_shared_entries=[
            dict(routes=["vless", "vless-2"], entries=["shared.example", "https://bad.example"])
        ]))
    snap = api.snapshot("overlaps", {})
    assert "shared.example" in str(snap) and "bad.example" not in str(snap)
    assert member not in json.dumps(api.routes(True))
    group = next(g for g in snap["overlaps"] if g["traffic"] == kind)
    one = group["samples"][0]
    assert one["address"] == member and member not in one["id"]
    request = dict(op="route_intersections_keep", revision=snap["revision"],
                   args=dict(member_id=one["id"], target_protocol=target))
    assert api.check(request)[0] == "H" and calls == []
    for field, value in (("member_id", member), ("target_protocol", "vmess")):
        with pytest.raises(Refusal):
            api.perform(dict(request, args=dict(request["args"], **{field: value})))
    with pytest.raises(Refusal):
        api.perform(dict(request, revision="stale"))
    api.cfg["write"] = False
    with pytest.raises(Refusal):
        api.perform(request)
    api.cfg["write"] = True
    lock = tmp_path / "lock"
    lock.mkdir()
    with pytest.raises(Refusal):
        api.perform(request)
    lock.rmdir()
    sets["unblockvlesspriority"].add(member)
    with pytest.raises(Refusal):
        api.perform(request)
    sets["unblockvlesspriority"].clear()
    assert not calls and not lock.exists()
    assert api.perform(request) == "done"
    assert calls == [["unblockvless" if kind == "tcp" else "unblockvless2udp", member]]
    assert not lock.exists()
    with pytest.raises(Refusal):
        api.perform(request)
    assert len(calls) == 1
    assert api.snapshot("overlaps", {})["runtime"] == 1


@pytest.mark.parametrize("ipset,expected", [(True, 2), (False, None)])
def test_separate_static_shared_and_live_overlaps(ipset, expected, monkeypatch):
    import route_intersections as ri
    import bk_mini.bridge as bridge

    b, a, api = fixture()
    sample = "203.0.113.7"
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        return SimpleNamespace(
            returncode=0 if ipset else 1,
            stdout="".join(
                f"create {s} hash:ip\nadd {s} {sample}\n"
                for s in (
                    "unblockvless",
                    "unblockvless2",
                    "unblockvlessudp",
                    "unblockvless2udp",
                )
            )
            if ipset
            else "",
        )

    monkeypatch.setattr(bridge.subprocess, "run", run)
    monkeypatch.setattr(
        ri,
        "analyze_route_intersections",
        lambda include_runtime: dict(file_count=0, allowed_shared_count=1),
    )
    result = api.routes(True)
    assert result["runtime"] == expected and result["conflicts"] == expected
    assert (
        result["files"] == 0
        and result["shared"] == 1
        and sample not in json.dumps(result)
    )
    if ipset:
        assert len(result["overlaps"]) == 2
        assert {v["traffic"] for v in result["overlaps"]} == {"tcp", "udp"}
        assert sorted(result["overlaps"][0]["routes"]) == ["vless", "vless2"]
    with pytest.raises(Refusal):
        api.check(
            dict(
                op="route_intersections_resolve",
                args=dict(target_route="vless.txt"),
                revision=result["revision"],
            )
        )
    assert calls == [["ipset", "save"]]


def test_route_map_uses_only_service_specific_entries():
    import service_routes as sr

    bot, _, api = fixture()
    items = [v for v in sr.route_service_items() if v["id"] in (
        "telegram", "youtube", "chatgpt_services"
    )]
    bot._route_tools_runtime = lambda: SimpleNamespace(service_items=lambda: items)
    tg = set(sr.service_route_entries("telegram"))
    yt = set(sr.service_route_entries("youtube"))
    chat = set(sr.service_route_entries("chatgpt_services"))
    assert {"acdn.tinkoff.ru", "tinkoff.ru"}.isdisjoint(tg)
    common = "accounts.google.com"
    assert common in yt & chat
    first, second = chat | tg, yt.copy()
    routes = {sr.PROTOCOL_ROUTES["vless"]: first, sr.PROTOCOL_ROUTES["vless2"]: second}
    bot._service_route_summary = lambda: sr.service_route_summary(items, route_entries=routes)

    def view():
        api.route_cache = None
        return {v["id"]: v for v in api.routes(False)["items"]}

    result = view()
    assert result["telegram"]["complete_protocols"] == ["vless"]
    assert result["youtube"]["specific_protocols"] == ["vless2"]
    assert result["chatgpt_services"]["specific_protocols"] == ["vless"]
    assert result["youtube"]["matches"]["vless"] == 1
    assert "youtube" not in api.pool("vless", {})["partial"]
    def web_label(key):
        return key_pool_web._service_route_display_label(bot._service_route_summary()[key])

    assert "Vless 1" not in web_label("youtube")
    address = next(iter(tg - sr._shared_service_entry_set()))
    first.remove(address)
    incomplete = view()["telegram"]
    assert incomplete["complete_protocols"] == []
    assert incomplete["specific_protocols"] == ["vless"]
    assert incomplete["matches"]["vless"] == len(tg) - 1
    assert "частично" not in web_label("telegram").lower()
    second.add(address)
    assert view()["telegram"]["specific_protocols"] == ["vless", "vless2"]
    assert "частично" in web_label("telegram").lower()
    first.add(address)
    duplicated = view()["telegram"]
    assert duplicated["complete_protocols"] == ["vless"]
    assert duplicated["specific_protocols"] == ["vless", "vless2"]
    second.clear()
    assert view()["youtube"]["specific_protocols"] == []
    assert view()["youtube"]["matches"]["vless"] == 1
    assert "только общие адреса" in web_label("youtube")
    first.clear()
    assert view()["telegram"]["specific_protocols"] == []


def test_telegram_move_leaves_independent_bank_entries_untouched(tmp_path):
    import service_routes as sr

    bank = {"tinkoff.ru", "acdn.tinkoff.ru"}
    first = tmp_path / "vless.txt"
    first.write_text("tinkoff.ru\nacdn.tinkoff.ru\ntelegram.org\n", encoding="utf-8")
    sr.apply_service_route("telegram", "vless2", unblock_dir=str(tmp_path), update_script=None)
    second = (tmp_path / "vless-2.txt").read_text(encoding="utf-8").splitlines()
    assert bank <= set(first.read_text(encoding="utf-8").splitlines())
    assert "telegram.org" in second
    assert bank.isdisjoint(second)


def test_route_projection_and_owner_confirmation():
    b, a, api = fixture()
    states = {
        "telegram": dict(
            complete_protocols=[],
            partial_protocols=["vless"],
            routes={"vless": {"matched": 2}},
            total=5,
        )
    }
    b._service_route_summary = lambda: states
    api.intersections = lambda sig: {}
    view = api.snapshot("routes", {})
    assert view["items"][0]["matches"]["vless"] == 2
    assert view["items"][0]["complete_protocols"] == []

    def move(service, target):
        assert service == "telegram" and target == "vless2"
        states[service].update(complete_protocols=[target], partial_protocols=[])
        return dict(changed=True)

    b._web_action_context = lambda: dict(
        apply_service_route=move, custom_checks_enabled=True
    )
    req = dict(
        op="service_route_apply",
        args=dict(service_key="telegram", target_protocol="vless2", add_check="0"),
        revision=view["revision"],
    )
    assert api.check(req)[0] == "W"
    api.cfg["write"] = False
    with pytest.raises(Refusal):
        api.perform(req)
    api.cfg["write"] = True
    assert api.perform(req) == "done"
    assert api.routes(False)["items"][0]["complete_protocols"] == ["vless2"]
    with pytest.raises(Refusal):
        api.perform(req)
    req["args"]["service_key"] = ""
    with pytest.raises(Refusal):
        api.check(req)


def test_partial_failure_does_not_claim_route_applied():
    b, a, api = fixture()
    api.intersections = lambda sig: {}
    b._web_action_context = lambda: dict(
        apply_service_route=lambda *args: dict(changed=True), custom_checks_enabled=True
    )
    with pytest.raises(Refusal) as exc:
        api.perform(
            dict(
                op="service_route_apply",
                args=dict(
                    service_key="telegram", target_protocol="vless2", add_check="0"
                ),
                revision=api.routes(True)["revision"],
            )
        )
    assert exc.value.code == "unknown"


def test_pool_labels_and_event_projection():
    b, a, api = fixture()
    b.keys[1] = "demo://hidden.example#%D0%9E%D1%81%D0%BB%D0%BE"
    b._load_custom_checks = lambda: [{"id": "test", "label": "Сервис A"}]
    b._service_route_summary = lambda: {
        "telegram": {"complete_protocols": ["vless2"]},
        "youtube": {"complete_protocols": ["vless"]},
    }
    b._event_history_snapshot = lambda limit: [
        dict(
            action="key_switch_auto",
            protocol="vless",
            source="telegram_auto_failover",
            service="telegram",
            key_hash=b._hash_key(b.keys[1])[:12],
            details={"reason": b.token},
            message=b.keys[1],
        ),
        dict(action="web_command_start", service="update", message=b.token),
        dict(
            action="key_switch",
            source="web_pool_apply",
            details={"reason": "manual install"},
        ),
    ]
    pool = api.snapshot("pools", {"q": "оСлО"})
    assert pool["count"] == 1 and pool["rows"][0]["name"] == "Осло"
    assert pool["core"] == ["youtube"] and pool["checks"][0]["label"] == "Сервис A"
    history = api.snapshot("journal", {})["events"]
    assert history[0]["service"] == "Telegram" and history[0]["source"] == "auto"
    assert history[0]["key"] == "Осло" and not history[0]["reason"]
    assert history[1]["command"] == "update"
    assert history[2]["source"] == "web" and history[2]["reason"] == "manual install"
    payload = json.dumps([pool, history])
    for key in (b.token, "hidden.example", b.keys[1], b._hash_key(b.keys[1])[:12]):
        assert key not in payload


@pytest.mark.parametrize(
    "name",
    [
        "https://private.example",
        "10.0.0.3",
        "proxy.example",
        "id@host",
        "uuid=abc",
        "123456789",
        "a" * 40,
        "demo\u202e",
        "a%3Ab",
        "user:password",
        "bad<script>",
    ],
)
def test_private_label_omitted(name):
    from bk_mini.bridge import safe_name, key_name

    assert not safe_name(name)
    assert not key_name(None, "abc://user@no-label.example")


def test_learning_is_guarded_and_persistent(tmp_path):
    import ast
    import os
    import tempfile

    b, a, api = fixture()
    path = tmp_path / "call_learning_paused.json"
    tree = ast.parse((ROOT / "app/bot.py").read_text("utf-8"))
    tree.body = [
        n
        for n in tree.body
        if isinstance(n, ast.FunctionDef)
        and n.name
        in {"_write_json_file", "_write_json_file_private", "_pause_call_learning"}
    ]
    ns = dict(
        os=os,
        tempfile=tempfile,
        json=json,
        TELEGRAM_CALL_LEARNING_ENABLED=True,
        TELEGRAM_CALL_LEARNING_AUTO_ENABLED=True,
        _call_learning_preference=str(path),
        _call_learning_control=threading.Lock(),
        _call_learning_paused=threading.Event(),
    )
    exec(compile(tree, "bot.py", "exec"), ns)
    b._pause_call_learning = ns["_pause_call_learning"]
    b._telegram_call_learning_snapshot = lambda: dict(
        enabled=True, auto_enabled=True, paused=ns["_call_learning_paused"].is_set()
    )
    for pause in (True, False):
        req = dict(
            op="call_learning",
            args=dict(paused=str(int(pause))),
            revision=api.snapshot("calls", {})["revision"],
        )
        assert api.check(req)[0] == "H"
        assert api.perform(req) == "done"
        assert json.loads(path.read_text()) == {"paused": pause}
        assert api.snapshot("calls", {})["paused"] == pause
        with pytest.raises(Refusal):
            api.check(req)


def test_address_pages_keep_comments_and_opaque_rows():
    b, a, api = fixture()
    file = "vless.txt"
    private = "private:password@masked"
    b.files[file] = (
        "# note\n"
        + private
        + "\n"
        + "".join(f"site-{i}.example\n" for i in range(2400))
    )
    first = api.snapshot("list", dict(list_name=file))
    second = api.snapshot("list", dict(list_name=file, page="1"))
    assert first["pages"] > 1 and first["hidden"] == 2
    assert private not in str(first) and "# note" not in str(first)
    assert "site-0.example" not in second["content"]
    args = dict(
        list_name=file, page="1", content="*.safe.example\n192.0.2.0/24\n2001:db8::1"
    )
    request = dict(op="save_unblock_list", args=args, revision=second["revision"])
    level, form = api.check(request)
    assert level == "H" and "page" not in form
    lines = form["content"][0].splitlines()
    assert set(first["content"].splitlines()).issubset(lines)
    assert private in lines and "# note" in lines and "2001:db8::1" in lines
    assert not set(second["content"].splitlines()).intersection(lines)
    b.files[file] += "concurrent.example\n"
    with pytest.raises(Refusal) as err:
        api.check(request)
    assert err.value.code == "changed"


@pytest.mark.parametrize(
    "url",
    [
        "http://example.org/",
        "https://127.0.0.1/s",
        "https://user@example.org/x",
        "https://localhost/",
        "https://example.org/#secret",
        "vless://a\nhttps://example.org/",
    ],
)
def test_reject_unsafe_import(url):
    b, a, api = fixture()
    req = dict(
        op="pool_import",
        args=dict(
            type="vless", import_payload=url, subscription_name="", send_router_hwid="0"
        ),
        revision=api.snapshot("pools", {})["revision"],
    )
    with pytest.raises(Refusal):
        api.check(req)


def test_private_input_confirmation_cannot_be_replaced():
    b, a, api = fixture()
    sid, _ = a.exchange(evidence(b.token))
    val = "vless://synthetic@demo.example"
    req = dict(
        op="install",
        args=dict(type="vless", key=val),
        revision=api.snapshot("overview", {})["revision"],
    )
    intent = api.prepare(sid, req)
    assert val not in str(intent) and val not in str(a.pending)
    with pytest.raises(Refusal):
        a.execute(
            sid,
            intent["id"],
            api.perform,
            entry=val + "2",
            confirmation=intent["confirmation"],
        )
    api.cfg["write"] = False
    a.execute(
        sid, intent["id"], api.perform, entry=val, confirmation=intent["confirmation"]
    )
    for _ in range(100):
        if a.state(sid, intent["id"])["state"] != "running":
            break
        time.sleep(0.01)
    assert a.state(sid, intent["id"])["state"] == "readonly" and not b.writes


@pytest.mark.parametrize("as_dict", [False, True])
def test_menu_is_private_idempotent_and_removable(monkeypatch, as_dict):
    from bk_mini.server import Runtime

    types = SimpleNamespace(
        MenuButtonWebApp=lambda *, type, text, web_app: SimpleNamespace(
            type=type, text=text, web_app=web_app
        ),
        WebAppInfo=SimpleNamespace,
        MenuButtonDefault=lambda: SimpleNamespace(type="default"),
    )
    monkeypatch.setitem(sys.modules, "telebot", SimpleNamespace(types=types))
    runtime = Runtime.__new__(Runtime)
    runtime.config = dict(origin="https://mini.example")
    updates = []

    def get(*, chat_id):
        assert chat_id == 42
        current = updates[-1] if updates else types.MenuButtonDefault()
        if as_dict and current.type == "web_app":
            return SimpleNamespace(
                type=current.type, text=current.text, web_app=vars(current.web_app)
            )
        return current

    def put(*, chat_id, menu_button):
        assert chat_id == 42
        updates.append(menu_button)
        return True

    runtime.b = SimpleNamespace(
        bot=SimpleNamespace(get_chat_menu_button=get, set_chat_menu_button=put)
    )
    runtime.sync_menu(42, True)
    runtime.sync_menu(42, True)
    assert len(updates) == 1 and updates[0].web_app.url == "https://mini.example/"
    assert (updates[0].type, updates[0].text) == ("web_app", "Mini App")
    runtime.sync_menu(42, False)
    assert updates[-1].type == "default"
    with pytest.raises(Refusal):
        runtime.sync_menu(0, True)
    updates.append(
        types.MenuButtonWebApp(
            type="web_app",
            text="Other",
            web_app=types.WebAppInfo(url="https://different.example"),
        )
    )
    runtime.sync_menu(42, False)
    assert len(updates) == 3


def test_finished_actions_do_not_exhaust_intent_slots():
    b, a, api = fixture()
    sid, _ = a.exchange(evidence(b.token))
    request = dict(
        op="start", revision=api.snapshot("overview", {})["revision"], args={}
    )
    held = api.prepare(sid, request)["id"]
    completed = []
    for _ in range(24):
        ident = api.prepare(sid, request)["id"]
        a.execute(sid, ident, lambda _: "done")
        for j in range(200):
            if a.state(sid, ident)["state"] == "done":
                break
            time.sleep(0.005)
        assert a.state(sid, ident)["state"] == "done"
        completed.append(ident)
    assert len(a.pending) == 12 and a.state(sid, held)["state"] == "confirm"
    with pytest.raises(Refusal):
        a.execute(sid, completed[0], lambda _: pytest.fail("replay"))
    a.revoke()


@pytest.mark.parametrize("available,rss,result", [
    (None, 90000, "unknown"), (170000, 0, "unknown"), (0, 85000, "unknown"),
    (92159, 90000, "critical"), (92160, 90000, "pause"), (92161, 90000, "pause"),
    (124999, 90000, "pause"), (125000, 90000, "limited"), (125001, 90000, "limited"),
    (159999, 90000, "limited"), (160000, 90000, "ready"), (160001, 90000, "ready"),
    (170000, 87039, "ready"), (170000, 87040, "ready"), (170000, 87041, "ready"),
    (170000, 112639, "ready"), (170000, 112640, "critical"), (170000, 112641, "critical"),
])
def test_interactive_limits(available, rss, result):
    from router_health_runtime import interactive_memory_policy
    limits = dict(critical_available_kb=92160, pause_available_kb=125000,
                  slow_available_kb=160000, watchdog_hard_bot_rss_kb=112640,
                  watchdog_soft_bot_rss_kb=87040)
    assert interactive_memory_policy(available, rss, limits) == result
    b, _, api = fixture()
    b.router_health = SimpleNamespace(memory_limits=limits)
    b._available_memory_kb = lambda: available
    b._process_rss_kb = lambda: rss
    b._get_pool_probe_progress = lambda: {}
    for op in ("call_learning", "pool_import"):
        if result == "ready" or (op == "call_learning" and result == "limited"):
            api.check_memory(op)
        else:
            with pytest.raises(Refusal):
                api.check_memory(op)


def test_memory_rechecked_under_gate():
    b, _, api = fixture()
    b.router_health = SimpleNamespace(memory_limits={})
    b._available_memory_kb = lambda: 175000
    b._process_rss_kb = lambda: 94000
    req = apply_request(api)
    api.check(req)
    b._available_memory_kb = lambda: 70000
    with pytest.raises(Refusal) as error:
        api.perform(req)
    assert error.value.code == "memory"


def test_separate_probe_evidence():
    from probe_cache import probe_diagnostics, update_key_probe_cache_entry
    cache = {}
    update_key_probe_cache_entry(cache, "vless", "fixture", tg_ok=True, yt_ok=True, now=100)
    update_key_probe_cache_entry(cache, "vless", "fixture", tg_ok=False, tg_error_code="tls_error",
                                 now=7000, allow_recent_success_downgrade=True)
    entry = next(iter(cache.values()))
    entry["timeout_reason"] = "PRIVATE"
    info = probe_diagnostics(entry, now=7001)
    assert info["pair_ts"] == info["yt_checked_ts"] == info["last_success_ts"] == 100
    assert "TLS" in info["probe_note"] and "PRIVATE" not in str(info)
    assert "YouTube — прошлый результат" in info["probe_note"]
    compact = probe_diagnostics(entry, now=7001, compact=True)
    assert compact[1:4] == [100, 100, 100]
    assert compact[5] == "Ошибка TLS" and compact[8] and "PRIVATE" not in str(compact)


def test_manual_assignments_are_not_unused():
    from web_status_builder import cached_protocol_status
    def status(n):
        return cached_protocol_status("fixture", {}, [], {}, required_services=(), manual_count=n)
    assert status(4)["label"] == "Назначены адреса" and status(4)["api_ok"] is None
    assert status(0)["label"] == "Не используется"
    assert status(None)["label"] == "Список недоступен"


@pytest.mark.parametrize("message,category", [
    ("invalid uri", "формата"), ("unsupported feature", "параметр"),
    ("server_dns", "DNS сервера"), ("target_dns", "DNS цели"),
    ("connection refused", "TCP"), ("certificate", "TLS"),
    ("quic", "QUIC"), ("timed out", "время"), ("HTTP 403", "HTTP"),
    ("unknown", "нет подтверждения"),
])
def test_diagnostic_labels_never_echo_private_errors(message, category):
    from probe_cache import probe_failure_label
    label = probe_failure_label(message + " private-fixture")
    assert category in label and "private" not in label


@pytest.mark.parametrize('outcome,expected', [('done', 'done'), ('private-detail', 'unknown')])
def test_expired_worker_only_reports_a_short_result(outcome, expected):
    bot, access, bridge = fixture()
    clock = [0]
    access.tick = lambda: clock[0]
    def login():
        return access.exchange(evidence(bot.token))[0]

    def prepare(sid):
        request = dict(op="call_learning", args={"paused": True})
        return access.prepare(sid, request, "W", "private")["id"]

    ready, finish, runs = threading.Event(), threading.Event(), []
    def worker(request):
        runs.append(1)
        ready.set()
        finish.wait(5)
        return outcome

    sid = login()
    key = prepare(sid)
    try:
        access.execute(sid, key, worker)
        assert ready.wait(2)
        clock[0] = 601
        fresh = login()
        assert sid not in access.sessions
        assert bridge.snapshot("overview", {})["action_busy"]
        assert access.last_result() is None
        with pytest.raises(Refusal) as exc:
            access.execute(fresh, prepare(fresh), worker)
        assert exc.value.code == "busy"
    finally:
        finish.set()
    for _ in range(200):
        if not access.busy:
            break
        time.sleep(.01)
    assert runs == [1] and not access.busy
    with pytest.raises(Refusal):
        access.state(fresh, key)
    assert bridge.snapshot("overview", {})["last_action"] == expected
    clock[0] += 300
    assert access.last_result() is None
    access.revoke()
    assert access.recent is None


@pytest.mark.parametrize("total", [0, 1, 25, 128, 129, 501, 1001])
def test_pool_pages_only_format_visible_rows(monkeypatch, total):
    import bk_mini.bridge as bridge
    b, _, api = fixture()
    b.keys[:] = ["fixture-" + str(i) for i in range(total)]
    b.current = {"vless": b.keys[total // 2]} if total else {}
    if not total:
        monkeypatch.setattr(b, "_load_key_probe_cache", lambda: {})
    calls = []
    monkeypatch.setattr(bridge, "key_name", lambda _, v: calls.append(1) or ("Ю" * 48 + v[-2:]))
    query = {"batch": "1", "type": "vless", "sort": "original"}
    indexes = []
    seq = set()
    while True:
        calls.clear()
        page = api.snapshot("pools", dict(query, offset=str(len(indexes))))
        assert page["count"] == max(0, total - 1)
        assert len(calls) <= len(page["rows"]) + bool(total) + 1
        assert not total or page["current"]["index"] == total // 2 + 1
        assert len(json.dumps(page, ensure_ascii=False, separators=(",", ":")).encode()) <= 65536
        seq.add(page["sequence"])
        indexes.extend(item["index"] for item in page["rows"])
        if len(indexes) >= page["count"]:
            break
        assert page["rows"]
    assert indexes == [i + 1 for i in range(total) if i != total // 2]
    assert len(seq) == 1
    if total >= 25:
        b.current = {"vless": b.keys[0]}
        assert api.snapshot("pools", query)["sequence"] not in seq
        assert api.snapshot("pools", dict(query, q="missing"))["count"] == 0
        assert api.snapshot("pools", dict(query, filter="unknown"))["count"] <= total - 1


@pytest.mark.parametrize("source,service,trigger,reason,expected", [
    ("telegram_auto_failover", "telegram", "", "Read timed out", "не ответил"),
    ("telegram_auto_failover", "telegram", "telegram", "", "недоступность Telegram"),
    ("youtube_auto_failover", "youtube", "partial", "", "Часть проверок"),
    ("youtube_auto_failover", "youtube", "degraded", "", "снижение качества"),
    ("youtube_auto_failover", "youtube", "failed", "", "повторную проверку"),
    ("chatgpt_auto_failover", "chatgpt_services", "chatgpt_services", "", "ChatGPT / Codex"),
    ("chatgpt_auto_failover", "discord", "discord", "", "Discord"),
    ("chatgpt_auto_failover", "meta", "meta", "", "Instagram / Facebook"),
    ("telegram_auto_failover_recovery", "telegram", "", "", "прежний ключ"),
    ("youtube_auto_failover_recovery", "youtube", "degraded", "", "прерванная смена"),
    ("auto", "", "", "", "Причина не сохранена"),
])
def test_journal_safe_cause(source, service, trigger, reason, expected):
    b, _, api = fixture()
    private = "https://hidden.example/" + b.token
    details = dict(trigger=trigger, reason=reason + private, confirmation=private,
                   application=private, apply_mode="hot")
    b._event_history_snapshot = lambda limit: [
        dict(action=action, source=source, service=service, message=private, details=details)
        for action in ("key_switch_auto", "key_switch")
    ] + [dict(action="key_switch", source="web", details={"reason": "manual install"})]
    rows = api.snapshot("journal", {})["events"]
    for event in rows[:2]:
        assert event["event"] == "key_switch_auto" and expected in event["cause"]
        assert event["apply_mode"] == "hot"
    assert not rows[2]["cause"] and rows[2]["reason"] == "manual install"
    assert "hidden.example" not in json.dumps(rows) and b.token not in json.dumps(rows)
