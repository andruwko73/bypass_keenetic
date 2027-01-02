"""Narrow projection over the existing bot. No template HTML or free-form logs."""

import json
import math
import os
import re
import subprocess
import time
from functools import partial
from urllib.parse import unquote, urlsplit
import unicodedata

from .access import require

PROTOS = ("vless", "vless2", "vmess", "trojan", "hysteria2", "shadowsocks")
FILES = (
    "vless.txt",
    "vless-2.txt",
    "vmess.txt",
    "trojan.txt",
    "hysteria2.txt",
    "shadowsocks.txt",
)
# Local files already shipped with the ordinary web UI, never URLs from a request.
SERVICE_ICONS = frozenset(
    (
        "telegram",
        "youtube",
        "chatgpt",
        "claude",
        "gemini",
        "copilot",
        "perplexity",
        "grok",
        "deepseek",
        "discord",
        "chrome_remote_desktop",
        "instagram",
        "tiktok",
    )
)
PROFILES = ("youtube_vless2_rest_vless", "all_vless", "all_vless2")
COMMANDS = (
    "restart_services",
    "update",
    "rollback_update",
    "dns_on",
    "dns_off",
    "reboot",
    "remove",
)
DEDUPE_LOCK = "/tmp/bypass-runtime-dedupe.lock"
READS = (
    "overview",
    "pools",
    "subscriptions",
    "checks",
    "routes",
    "overlaps",
    "list",
    "journal",
    "health",
    "diagnostics",
    "operations",
    "calls",
    "commands",
    "access",
)
# W: confirm in Mini App. H: also require the single-use confirmation returned by the intent.
ACTIONS = {
    "install": ("type key", "overview", "H"),
    "pool_import": (
        "type import_payload subscription_name send_router_hwid",
        "pools",
        "H",
    ),
    "proxy_pause": ("paused", "overview", "H"),
    "call_learning": ("paused", "calls", "H"),
    "set_proxy": ("proxy_type", "overview", "W"),
    "start": ("", "overview", "W"),
    "set_app_mode": ("app_mode", "overview", "H"),
    "command": ("command", "commands", "H"),
    "pool_apply": ("type key_id", "pools", "W"),
    "pool_delete": ("type key_id", "pools", "H"),
    "pool_clear": ("type", "pools", "H"),
    "pool_probe": ("type", "pools", "W"),
    "pool_resume": ("", "operations", "W"),
    "pool_probe_cancel": ("", "operations", "W"),
    "pool_subscription_refresh": ("type subscription_id", "subscriptions", "W"),
    "pool_subscription_remove": ("type subscription_id", "subscriptions", "H"),
    "custom_check_add": ("preset label url", "checks", "H"),
    "custom_check_delete": ("id", "checks", "H"),
    "custom_checks_to_list": ("type", "checks", "H"),
    "save_unblock_list": ("list_name content", "list", "H"),
    "append_socialnet": ("list_name service_key", "list", "H"),
    "remove_socialnet": ("list_name service_key", "list", "H"),
    "service_route_apply": ("service_key target_protocol add_check", "routes", "H"),
    "service_profile_apply": ("profile_id", "routes", "H"),
    "route_list_move": ("source_list target_list", "routes", "H"),
    "route_intersections_resolve": ("target_route", "routes", "H"),
    "route_intersections_keep": ("member_id target_protocol", "overlaps", "H"),
    "route_diagnostics/save": (
        "label url device wan protocols direct_allowed revision",
        "diagnostics",
        "H",
    ),
    "route_diagnostics/remove": ("profile_id revision", "diagnostics", "H"),
    "route_diagnostics/run": ("profile_id revision", "diagnostics", "W"),
    "route_diagnostics/cancel": ("", "diagnostics", "W"),
}
ADVANCED = ("pool_", "service_", "custom_", "route_intersections")
HEALTH = (
    "available_kb",
    "used_kb",
    "total_kb",
    "cpu_percent",
    "bot_rss_kb",
    "xray_rss_kb",
    "temporary_rss_kb",
    "persistent_rss_kb",
    "flash_free_kb",
    "flash_total_kb",
    "flash_used_kb",
)
EVENTS = (
    "key_switch_auto",
    "route_intersections_resolve",
    "route_list_move",
    "script_action_start",
    "script_action_finish",
    "call_learning_pause",
    "call_learning_resume",
    "key_switch",
    "web_command_start",
    "web_command_finish",
    "pool_apply",
    "proxy_mode",
    "route_change",
    "subscription_refresh",
    "update",
    "rollback_update",
    "service_route",
    "service_profile",
    "list_update",
    "pool_probe",
    "manual_install",
    "service_route_apply",
    "service_profile_apply",
)


def number(x):
    return x if type(x) in (int, float) and math.isfinite(x) else None


def select(x, options, default=""):
    return x if x in options else default


def address(s):
    try:
        from route_profiles import probe_url

        probe_url(s)
        u = urlsplit(s)
        if re.fullmatch(
            r"(?:0[xX][0-9a-fA-F]+|[0-9]+)(?:\.(?:0[xX][0-9a-fA-F]+|[0-9]+))*\.?",
            u.hostname or "",
        ):
            return False
        return (
            u.scheme == "https"
            and u.hostname
            and not u.username
            and not u.password
            and not u.query
            and not u.fragment
            and u.port in (None, 443)
            and len(s) <= 512
            and not re.search(r"\s|\\|@", s)
        )
    except ValueError:
        return False


def editable_address(text):
    if not text or len(text) > 255:
        return False
    if ":" in text or "/" in text:
        from ipaddress import ip_network

        try:
            ip_network(text, strict=False)
            return "%" not in text
        except ValueError:
            return False
    return (
        bool(re.fullmatch(r"(?:\*\.)?[\w-]{1,63}(?:\.[\w-]{1,63})+\.?", text))
        and len(text) <= 253
    )


def list_safe(body):
    return len(body.encode()) <= 32768 and all(
        not line.strip() or editable_address(line.strip()) for line in body.splitlines()
    )


def page_of_addresses(body, page):
    # Only ordinary addresses leave the device. Preserve comments and non-address
    # rows server-side, including on large lists where only one page is changed.
    require(isinstance(page, str) and re.fullmatch(r"[0-9]{1,6}", page))
    pages = [[]]
    protected = []
    used = 0
    for line in body.splitlines():
        row = line.strip()
        if not row:
            continue
        if not editable_address(row):
            protected.append(row)
            continue
        size = len(row.encode()) + 1
        if used + size > 24576:
            used = 0
            pages.append([])
        used += size
        pages[-1].append(row)
    index = int(page)
    require(index < len(pages), 409, "changed")
    visible = pages[index]
    keep = [*protected]
    for n, rows in enumerate(pages):
        if n != index:
            keep.extend(rows)
    return dict(
        content="\n".join(visible),
        page=index,
        pages=len(pages),
        hidden=len(protected),
        count=len(visible),
    ), keep


def validate_input(op, args):
    value = args["key" if op == "install" else "import_payload"]
    require(value.strip() and len(value.encode()) <= 32768 and "\0" not in value)
    from protocol_catalog import PROTOCOL_URI_SCHEMES as schemes

    lines = [s.strip() for s in value.splitlines() if s.strip()]
    if op == "install":
        require(
            len(lines) == 1
            and lines[0].partition("://")[0].lower() in schemes[args["type"]]
        )
    elif len(lines) == 1 and lines[0].startswith("https://"):
        parsed = urlsplit(lines[0])
        require(
            address("https://" + parsed.netloc + "/")
            and not parsed.fragment
            and not re.search(r"[\s\\\x00-\x1f]", lines[0])
            and len(lines[0]) <= 2048
        )
        require(not args["subscription_name"] or safe_name(args["subscription_name"]))
        return
    else:
        require(args["send_router_hwid"] == "0" and not args["subscription_name"])
    require(
        all(
            re.fullmatch(
                r"(?:vless|vmess|ss|hy2|hysteria2|trojan)://[^\s#]+(?:#.*)?", s, re.I
            )
            for s in lines
        )
    )


def safe_name(value):
    # Only display an explicit label, never a host, userinfo or an opaque fallback.
    if not isinstance(value, str):
        return ""
    value = " ".join(unicodedata.normalize("NFKC", value).split())
    if (
        not value
        or len(value) > 96
        or any(
            unicodedata.category(c) in ("Cc", "Cf", "Cs") and c != "\u200d"
            for c in value
        )
    ):
        return ""
    if re.search(
        r"[:/@\\?#=%<>&]|[\w-]\.[^\W\d_]|(?:\d+\.){2}|\d{6}|[a-z0-9_-]{18}|(?:token|secret|passwd|password|api[_-]?key|uuid|hwid)\b",
        value,
        re.I,
    ):
        return ""
    return value


def key_name(bot, key):
    try:
        if key.startswith("vmess://"):
            return safe_name(bot._parse_vmess_key(key).get("ps"))
        if "://" in key and "#" in key:
            return safe_name(unquote(key.split("#", 1)[1], errors="strict"))
    except Exception:
        pass
    return ""


def auto_switch_cause(source, service, details):
    # Never forward message, reason or confirmation. They may contain a
    # proxy URL, an upstream error or a key. Only return fixed labels.
    if source == "telegram_auto_failover_recovery":
        return "Смена прервалась, восстановлен прежний ключ Telegram"
    if source == "youtube_auto_failover_recovery":
        return "Завершена прерванная смена ключа YouTube"
    trigger = details.get("trigger")
    if source == "youtube_auto_failover" or service == "youtube":
        if trigger == "degraded":
            return "Повторная проверка подтвердила снижение качества YouTube"
        if trigger == "partial":
            return "Часть проверок YouTube повторно завершилась ошибкой"
        if trigger in ("failed", "youtube"):
            return "YouTube не прошёл повторную проверку"
        return "Проверка YouTube завершилась ошибкой"
    if source == "telegram_auto_failover" or service == "telegram":
        reason = details.get("reason")
        if isinstance(reason, str) and any(
            word in reason[:220].lower() for word in ("timed out", "timeout", "тайм-аут")
        ):
            return "Telegram не ответил за отведённое время"
        if trigger == "telegram":
            return "Повторные проверки подтвердили недоступность Telegram"
        return "Не удалось подтвердить соединение с Telegram через прежний ключ"
    for name, label in (
        ("chatgpt_services", "ChatGPT / Codex"),
        ("chatgpt", "ChatGPT"), ("openai", "OpenAI"),
        ("discord", "Discord"), ("meta", "Instagram / Facebook"),
    ):
        if name == trigger or name == service:
            return "Не пройдена проверка сервиса " + label
    if source == "chatgpt_auto_failover":
        return "Не пройдена проверка сервиса на прежнем ключе"
    return "Причина не сохранена"


def event_source(source):
    if source in ("web_pool_apply", "web", "web_install", "web_key_install"):
        return "web"
    if source in ("telegram", "telegram_pool_apply", "bot"):
        return "telegram"
    if source in (
        "telegram_auto_failover",
        "youtube_auto_failover",
        "chatgpt_auto_failover",
        "auto_failover",
        "telegram_auto_failover_recovery",
        "youtube_auto_failover_recovery",
        "auto",
    ):
        return "auto"
    return select(source, ("mini",), "system")


class Bridge:
    def __init__(self, bot, access, config):
        self.b, self.access, self.cfg = bot, access, config
        self.digest = access.opaque
        self.route_cache = None
        self.overlap_cache = None

    def enabled(self):
        return self.b._app_mode_telegram_enabled() and not self.access.disabled

    def mode(self):
        require(self.enabled(), 403, "disabled")
        return self.b._load_app_runtime_mode()

    def snapshot(self, name, info):
        b = self.b
        mode = self.mode()
        require(name in READS, 404, "missing")
        require(
            not b._update_maintenance_active() or name in ("operations", "overview"),
            503,
            "maintenance",
        )
        proto = info.get("type", "vless")
        require(proto in PROTOS)
        opaque = self.digest
        if name == "access":
            return dict(count=len(self.access.sessions), write=self.cfg["write"])
        if name == "operations":
            command = b._get_web_command_state() or {}
            probe = b._get_pool_probe_progress() if mode == "advanced" else {}
            return dict(
                command=select(command.get("command"), COMMANDS),
                running=bool(command.get("running")),
                progress=number(command.get("progress")),
                started=number(command.get("started_at")),
                finished=number(command.get("finished_at")),
                success=command.get("success")
                if type(command.get("success")) is bool
                else None,
                checking=bool(probe.get("running")),
                paused=mode == "advanced"
                and not probe.get("running")
                and b._has_pool_probe_resume_payload(),
                checked=number(probe.get("checked")),
                total=number(probe.get("total")),
                revision=opaque(mode, probe.get("started_at")),
            )
        if name == "health":
            c = b._telegram_call_learning_snapshot()
            return dict(
                self.health(),
                dns=bool(b._dns_override_enabled()),
                learning=bool(
                    mode == "advanced"
                    and c.get("enabled")
                    and c.get("auto_enabled")
                    and not c.get("paused")
                ),
            )
        if name == "commands":
            active = bool(b._dns_override_enabled())
            return dict(dns=active, revision=opaque(mode, active, b.APP_VERSION_LABEL))
        if name == "overview":
            proxy = select(b.proxy_mode, PROTOS, "none")
            data = dict(
                version=b.APP_VERSION_LABEL,
                **getattr(b, "_client_proxy_state", lambda: dict(proxy_paused=False, proxy_mode="normal", proxy_revision=""))(),
                recovery=getattr(b, "_route_recovery_status", lambda: "")(),
                mode=mode,
                proxy=proxy,
                ready=bool(b.bot_ready),
                polling=bool(b.bot_polling),
                write=self.cfg["write"],
                health=self.health(),
                operation=self.snapshot("operations", {}),
                action_busy=bool(getattr(self.access, "busy", False)),
                last_action=self.access.last_result(),
            )
            if not b._update_maintenance_active():
                current = b._load_current_keys()
                data.update(
                    active={p: bool(current.get(p)) for p in PROTOS},
                    revision=opaque(mode, proxy, current, b.bot_ready, data["proxy_revision"]),
                )
                data["routes"] = self.routes(False)["items"]
            return data
        if name == "journal":
            return self.journal(mode)
        if name == "calls":
            c = b._telegram_call_learning_snapshot()
            return dict(
                enabled=bool(c.get("enabled")),
                paused=bool(c.get("paused")),
                watching=bool(c.get("watching")),
                routes=[p for p in PROTOS if p in (c.get("route_protocols") or [])],
                revision=opaque(
                    mode, c.get("enabled"), c.get("auto_enabled"), c.get("paused")
                ),
                auto=bool(c.get("auto_enabled")),
                added=len(c.get("added") or []),
                candidates=len(c.get("candidates") or []),
            )
        if name == "diagnostics":
            return self.diagnostics()
        if name == "overlaps":
            require(mode == "advanced", 403, "mode")
            signature = self.file_versions()
            revision = self.digest(mode, signature, self.assignments())
            details = self.intersections(signature, details=True)
            require(self.file_versions() == signature, 409, "changed")
            return dict(revision=revision, **details)
        if name == "routes":
            return self.routes(True)
        if name == "list":
            file = info.get("list_name")
            require(file in FILES)
            body = b._web_unblock_list_payload(file)["content"]
            page = str(info.get("page", "0"))
            projection, _ = page_of_addresses(body, page)
            return dict(
                file=file, **projection, revision=opaque(mode, file, body, page)
            )
        require(mode == "advanced", 403, "mode")
        if name in ("subscriptions", "checks"):
            offset = int(info.get("offset", 0))
            require(0 <= offset <= 100000)
        if name == "subscriptions":
            sources = (
                b._subscription_public_settings().get(proto, {}).get("sources") or []
            )
            rows = [
                dict(
                    id=opaque(proto, v["id"]),
                    name=safe_name(v.get("name")),
                    count=number(v.get("key_count")),
                    hwid=bool(v.get("hwid_enabled")),
                    last=number(v.get("last_success_at")),
                    error=bool(v.get("last_error")),
                )
                for v in sources[offset : offset + 25]
            ]
            return dict(
                rows=rows,
                total=len(sources),
                offset=offset,
                revision=opaque(mode, proto, sources),
            )
        if name == "checks":
            checks = b._load_custom_checks()
            page = checks[offset : offset + 25]
            return dict(
                total=len(checks),
                offset=offset,
                rows=[
                    dict(id=opaque(v["id"]), **meta)
                    for v, meta in zip(page, self.check_labels(page, offset))
                ],
                presets=[
                    v
                    for v in self.catalog()
                    if v["preset"] and v["id"] not in {c["id"] for c in checks}
                ],
                revision=opaque(mode, checks, self.file_versions()),
            )
        return self.pool(proto, info)

    def health(self):
        h = self.b._router_health_snapshot(compact=True)
        state = select(
            h.get("memory_state"), ("normal", "economy", "warning", "danger"), "unknown"
        )
        policy = select(
            h.get("memory_write_policy"),
            ("ready", "limited", "pause", "critical", "unknown"),
            "ready" if state in ("normal", "economy") else "unknown",
        )
        blocked = policy in ("pause", "critical", "unknown")
        available, slow = (
            number(h.get("available_kb")),
            number(h.get("memory_slow_available_kb")),
        )
        return dict(
            {k: number(h.get(k)) for k in HEALTH},
            memory=state,
            pressure=blocked,
            policy=policy,
            measured=h.get("health_processes_measured") is not False,
            background_rss=bool(
                state == "economy"
                and available
                and slow is not None
                and available >= slow
            ),
            age=number(h.get("health_age_seconds")),
            stale=bool(h.get("health_stale")),
            refreshing=bool(h.get("health_refreshing")),
            failed=bool(h.get("health_refresh_failed")),
            storage=select(
                h.get("flash_storage_kind"), ("internal", "usb", "external")
            ),
        )

    def check_memory(self, op="", args=None):
        # Called both when preparing the intent and under mutation_gate on execution.
        if not hasattr(self.b, "router_health"):
            require(not self.health()["pressure"], 503, "memory")
            return
        from router_health_runtime import interactive_memory_policy

        policy = interactive_memory_policy(
            self.b._available_memory_kb(),
            self.b._process_rss_kb(),
            self.b.router_health.memory_limits,
        )
        require(policy != "unknown", 503, "unavailable")
        require(policy not in ("pause", "critical"), 503, "memory")
        heavy = op in (
            "pool_import", "pool_probe", "pool_resume", "pool_subscription_refresh",
            "service_profile_apply", "route_intersections_resolve", "route_diagnostics/run",
            "route_intersections_keep",
        ) or (op == "command" and (args or {}).get("command") in ("update", "rollback_update"))
        if heavy:
            require(policy == "ready", 503, "reserve")
            require(not self.b._get_pool_probe_progress().get("running"), 409, "busy")

    def journal(self, mode):
        b = self.b
        events = b._event_history_snapshot(limit=50)
        names = {}
        if mode == "advanced" and any(e.get("key_hash") for e in events):
            active = b._load_current_keys()
            pools = b._key_pools_read_snapshot(active)
            wanted = {(e.get("protocol"), e.get("key_hash")) for e in events}
            for proto in PROTOS:
                for i, key in enumerate(pools.get(proto, []), 1):
                    index = (proto, b._hash_key(key)[:12])
                    if index in wanted:
                        names[index] = (
                            (key_name(b, key) or "Ключ № " + str(i))
                            if index not in names
                            else ""
                        )
        services = {v["id"]: v["label"] for v in self.catalog()}
        entries = []
        for e in events:
            action = select(e.get("action") or e.get("event"), EVENTS, "event")
            proto = select(e.get("protocol"), PROTOS)
            source = event_source(e.get("source"))
            if action == "key_switch" and source == "auto":
                action = "key_switch_auto"
            service = e.get("service")
            detail = e.get("details") if isinstance(e.get("details"), dict) else {}
            entries.append(
                dict(
                    event=action,
                    cause=auto_switch_cause(e.get("source"), service, detail)
                    if action == "key_switch_auto" else "",
                    apply_mode=select(detail.get("apply_mode"), ("hot", "restart")),
                    ts=number(e.get("ts") or e.get("timestamp")),
                    source=source,
                    proto=proto,
                    level=select(e.get("level"), ("error", "warning", "warn"), "info"),
                    command=select(service, COMMANDS + ("remove",)),
                    profile=select(service, PROFILES),
                    service=services.get(service, ""),
                    key=names.get((proto, e.get("key_hash")), ""),
                    reason=select(
                        detail.get("reason"),
                        (
                            "manual install",
                            "manual pool apply",
                            "manual active key refresh",
                        ),
                    ),
                    recovery=e.get("source")
                    in (
                        "telegram_auto_failover_recovery",
                        "youtube_auto_failover_recovery",
                    ),
                )
            )
        return dict(events=entries)

    def check_labels(self, checks, offset=0):
        catalog = {v["id"]: v for v in self.catalog()}
        return [
            dict(
                label=catalog.get(v.get("id"), {}).get("label")
                or safe_name(v.get("label"))
                or f"Проверка № {i}",
                icon=catalog.get(v.get("id"), {}).get("icon", ""),
            )
            for i, v in enumerate(checks, 1 + offset)
        ]

    def pool(self, proto, info):
        from probe_cache import probe_diagnostics, service_checked_at
        b = self.b
        active = b._load_current_keys()
        pools = b._key_pools_read_snapshot(active)
        values = pools.get(proto, [])
        cache = b._load_key_probe_cache()
        web = b._key_pool_web()
        states = {v["id"]: v for v in self.assignments() if "complete_protocols" in v}
        core = web.core_services_for_protocol(states, proto)
        partial = [
            k
            for k in ("telegram", "youtube")
            if k not in core
            and proto in states.get(k, {}).get("partial_protocols", [])
            and proto in states[k].get("specific_protocols", PROTOS)
        ]
        checks = web.protocol_custom_checks(b._load_custom_checks(), states, proto)
        visible = set(core).union(partial)
        offset = int(info.get("offset", 0))
        require(0 <= offset <= 100000)
        batch = info.get("batch") == "1"
        limit = 128 if batch else 25

        def make_row(i):
            value = values[i - 1]
            r = cache.get(b._hash_key(value)) or {}

            def state(field):
                return select(
                    web.web_probe_state(r, field), ("ok", "warn", "fail"), "unknown"
                )

            return dict(
                id=self.digest(proto, value),
                index=i,
                name=key_name(b, value),
                tg_ts=number(service_checked_at(r, "tg")),
                active=active.get(proto) == value,
                tg=state("tg_ok"),
                yt=state("yt_ok"),
                score=number(web.web_probe_quality_score(r)),
                ms=number(r.get("tg_latency_ms")),
                mb=number(r.get("yt_throughput_mbps")),
                ts=number(r.get("ts")),
            )

        def extras(probe):
            states = web.web_custom_probe_states(probe, checks)
            return [select(states.get(v.get("id")), ("ok", "warn", "fail"), "unknown")
                    for v in checks]

        def details(row):
            if row is not None and "extra" not in row:
                probe = cache.get(b._hash_key(values[row["index"] - 1])) or {}
                if probe:
                    row["evidence"] = probe_diagnostics(probe, compact=True)
                if (row["active"] and getattr(b, "bot_ready", False)
                        and getattr(b, "bot_polling", False)
                        and getattr(b, "_telegram_route_protocol", lambda: None)() == proto):
                    row["polling"] = True
                    row.update(tg="ok")
                row["extra"] = extras(probe)
            return row

        revision = self.digest("advanced", proto, values, active)
        term = str(info.get("q", ""))[:64].strip().casefold()
        status = info.get("filter")

        def matches(row):
            if (
                term
                and term not in str(row["index"])
                and term not in row["name"].casefold()
            ):
                return False
            if status not in ("ok", "fail", "unknown"):
                return True
            pair = (
                ([row["tg"]] if "telegram" in visible else [])
                + ([row["yt"]] if "youtube" in visible else [])
                + (extras(cache.get(b._hash_key(values[row["index"] - 1])) or {}) if checks else [])
            )
            if status == "unknown":
                return not pair or all(s == "unknown" for s in pair)
            if status == "ok":
                return "ok" in pair and not set(pair).intersection(("fail", "warn"))
            if status == "fail":
                return bool(set(pair).intersection(("fail", "warn")))
            return True

        def rank(row):
            sort = info.get("sort")
            if sort in ("tg", "yt"):
                return ("ok", "warn", "fail", "unknown").index(row[sort])
            return -(row.get(sort) or 0) if sort in ("score", "ts") else row["index"]

        # The normal pool walk needs all indices for consistency, but only
        # one page of labels, probe states and opaque row identifiers.
        current = active.get(proto)
        indices = [i for i, value in enumerate(values, 1) if value != current]
        active_row = next((make_row(i) for i, v in enumerate(values, 1) if v == current), None)
        if (not term and status not in ("ok", "fail", "unknown")
                and info.get("sort") in (None, "", "original")):
            page = map(make_row, indices[offset:offset + limit])
        else:
            filtered = [r for r in map(make_row, indices) if matches(r)]
            filtered.sort(key=rank)
            indices = [r["index"] for r in filtered]
            page = filtered[offset:offset + limit]
        result = dict(
            assigned_count=(b._manual_route_count(proto, core, checks) if hasattr(b, "_manual_route_count") else 0),
            core=core,
            partial=partial,
            checks=self.check_labels(checks),
            current=details(active_row),
            rows=[],
            count=len(indices),
            counts=[len(pools.get(p, [])) for p in PROTOS],
            revision=revision,
        )
        if batch:
            # Do not join pages with different ordering or different check columns.
            result["sequence"] = self.digest(
                "pool-order", revision, indices,
                core, partial, result["checks"],
            )
        # Count UTF-8 bytes as rows are added. Avoid repeatedly encoding the
        # entire pool and holding details for rows that won't be sent.
        def size(obj):
            return len(json.dumps(obj, ensure_ascii=False, separators=(",", ":")).encode())

        remaining = 65536 - size(result)
        for candidate in page:
            item = details(candidate)
            remaining -= size(item) + bool(result["rows"])
            if remaining < 0:
                require(bool(result["rows"]), 413, "limit")
                break
            result["rows"].append(item)
        return result

    def catalog(self):
        return [
            dict(
                id=v["id"],
                label=v["label"],
                preset=bool(v.get("is_custom_check")),
                icon=select(v.get("icon") or v["id"], SERVICE_ICONS),
            )
            for v in self.b._route_tools_runtime().service_items()
            if re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", v["id"])
        ][:64]

    def file_versions(self):
        items = []
        for f in FILES:
            try:
                stat = os.stat(self.b._unblock_list_path(f[:-4]))
                items.append((stat.st_ino, stat.st_mtime_ns, stat.st_size))
            except FileNotFoundError:
                items.append(None)
        return items

    def assignments(self):
        signature = self.file_versions()
        cached = self.route_cache
        if cached and cached[0] == signature and time.monotonic() - cached[2] < 5:
            return cached[1]
        raw = self.b._service_route_summary()
        states = self.b._sanitize_light_service_route_states(raw)
        items = []
        for item in self.catalog():
            key = item["id"]
            r = raw.get(key, {})
            if "specific_protocols" in r:
                item["specific_protocols"] = [
                    p for p in r["specific_protocols"] if p in PROTOS
                ]
            counts = {
                p: number((r.get("routes") or {}).get(p, {}).get("matched"))
                for p in PROTOS
            }
            items.append(
                dict(
                    item,
                    **{
                        field: [p for p in states[key].get(field, []) if p in PROTOS]
                        for field in ("complete_protocols", "partial_protocols")
                        if key in states
                    },
                    total=number(r.get("total")),
                    matches=counts,
                )
            )
        self.route_cache = (signature, items, time.monotonic())
        return items

    def routes(self, full):
        signature = self.file_versions()
        items = self.assignments()
        if not full:
            return dict(
                items=[
                    x
                    for x in items
                    if x["id"]
                    in ("telegram", "youtube", "chatgpt_services", "chatgpt", "openai")
                ][:3]
            )
        return dict(
            items=items,
            revision=self.digest(self.mode(), signature, items),
            **self.intersections(signature),
        )

    def intersections(self, signature, *, details=False):
        # The HTML helper can schedule changes. The two read-only analyses
        # below never trigger repair and keep dynamic sets out of file moves.
        import route_intersections as ri

        key = (signature, ri.runtime_ipset_signature())
        cached = self.overlap_cache
        if not details and cached and cached[0] == key and time.monotonic() - cached[1] < 10:
            return cached[2]
        static = ri.analyze_route_intersections(include_runtime=False)
        files = number(static.get("file_count"))
        shared = number(static.get("allowed_shared_count"))
        valid = False

        def snapshot(command, **kw):
            nonlocal valid
            # One bounded read. No fallback to dozens of per-set commands.
            if command != ["ipset", "save"]:
                raise OSError("no snapshot")
            proc = subprocess.run(command, **kw)
            valid = proc.returncode == 0 and any(
                line.startswith(("create ", "add "))
                for line in (proc.stdout or "").splitlines()
            )
            return proc

        dynamic = ri.analyze_runtime_route_intersections(run_command=snapshot)
        runtime = number(dynamic.get("count")) if valid else None
        issues = dynamic.get("issues", []) if valid else []
        by_route = {f[:-4]: p for p, f in zip(PROTOS, FILES)}
        traffic = {
            name: kind for sets in ri.ROUTE_IPSET_SETS.values() for name, kind in sets
        }
        groups = [
            dict(
                traffic=next(
                    (
                        traffic[name]
                        for name in item.get("set_names", [])
                        if name in traffic
                    ),
                    "",
                ),
                routes=[by_route[r] for r in item.get("routes", []) if r in by_route],
                matches=number(item.get("match_count")),
            )
            for item in issues[:12]
        ]
        total = files + runtime if files is not None and runtime is not None else None
        result = dict(
            conflicts=total,
            files=files,
            shared=shared,
            runtime=runtime,
            overlaps=groups,
            truncated=bool(
                static.get("truncated")
                or len(issues) > len(groups) or len(issues) >= ri.MAX_ISSUES
                or (files or 0) >= ri.MAX_ISSUES
            ),
        )
        if not details:
            self.overlap_cache = (key, time.monotonic(), result)
            return result

        # Only an explicit, authenticated read gets address details. Never
        # add them to the shared summary cache, action log or confirmation URL.
        import ipaddress

        def entries(items):
            rows = []
            for item in items[:20]:
                values = item.get("entries") or [item.get("entry")]
                names = []
                for raw in values[:2]:
                    value = str(raw or "").split("#", 1)[0].strip()
                    if re.fullmatch(r"[a-zA-Z0-9_.*:-]{1,253}(?:/[0-9]{1,3})?", value):
                        names.append(value)
                rows.append(dict(names=names, routes=[
                    by_route[r] for r in item.get("routes", []) if r in by_route
                ]))
            return rows

        result["file_rows"] = entries(static.get("issues", []))
        result["shared_rows"] = entries(static.get("allowed_shared_entries", []))
        result["truncated"] |= bool(
            static.get("allowed_shared_truncated") or (shared or 0) > 20 or (files or 0) > 20
        )
        for group, issue in zip(groups, issues):
            group["samples"] = []
            for value in issue.get("samples", [])[:8]:
                try:
                    nets = [ipaddress.ip_network(v, strict=False) for v in value.split(" / ")]
                except (ValueError, AttributeError):
                    continue
                if len(nets) not in (1, 2):
                    continue
                if len(value) > 96 or not re.fullmatch(r"[0-9a-fA-F.:/ ]+", value):
                    continue
                item = dict(address=value)
                if len(nets) == 1 and "/" not in value and len(group["routes"]) == 2:
                    item["id"] = self.digest("member", signature, group["routes"], group["traffic"], value)
                group["samples"].append(item)
        return result

    def keep_member(self, form):
        # The pair and host come only from the fresh server-side analysis.
        import route_intersections as ri
        import service_routes as sr

        host, routes, kind = form["member"]
        target = form["target_protocol"][0]
        names = {p: next(name for name, k in ri.ROUTE_IPSET_SETS[FILES[PROTOS.index(p)][:-4]]
                         if k == kind) for p in routes}
        other = next(p for p in routes if p != target)
        keep, drop = names[target], names[other]
        protected = {
            ri.ROUTE_PRIORITY_IPSET_SETS.get(FILES[PROTOS.index(p)][:-4], {}).get(kind)
            for p in routes
        } - {None}

        def current():
            return ri.read_runtime_ipset_members_map(
                {keep, drop} | protected, run_command=subprocess.run, strict=True
            )

        try:
            members = current()
        except (OSError, RuntimeError, subprocess.SubprocessError):
            require(False, 409, "changed")
        require(host in members[keep] and host in members[drop], 409, "changed")
        priorities = set().union(*(members[p] for p in protected))
        require(not sr._runtime_network_in_priority(
            sr._runtime_ip_network(host), sr._runtime_priority_networks(priorities)
        ), 409, "priority")
        require(self.file_versions() == form["versions"], 409, "changed")
        require(not any(os.path.lexists(p) for p in (
            "/tmp/bypass-unblock-ipset.lock", "/tmp/bypass-redirect-iptables-ipv4.lock",
            DEDUPE_LOCK + ".dns",
        )), 409, "busy")
        self.overlap_cache = None
        try:
            done = subprocess.run(
                ["ipset", "del", drop, host], timeout=3,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            )
            after = current()
            if done.returncode or host not in after[keep] or host in after[drop]:
                return "partial"
        except (OSError, RuntimeError, subprocess.SubprocessError):
            return "unknown"
        return "done"

    def diagnostics(self):
        from route_profiles import profile_fingerprint

        data = self.b._route_diagnostics().payload()
        runtime = data["diagnostics"]
        profiles = []
        for i, v in enumerate(data["profiles"][:8]):
            result = runtime.get("results", {}).get(v["id"]) or {}
            valid = (
                result.get("profile_fingerprint") == profile_fingerprint(v)
                and result.get("generation") == data["generation"]
                and time.time() - float(result.get("checked_at") or 0) < 900
            )
            rows = []
            for w in result.get("windows", [])[:4] if valid else ():
                m = w.get("metrics", {})
                rows.append(
                    dict(
                        proto=select(
                            w.get("identity", {}).get("protocol"), PROTOS + ("direct",)
                        ),
                        ms=number(m.get("median_ms")),
                        p95=number(m.get("p95_ms")),
                    )
                )
            profiles.append(
                dict(
                    id=self.digest(v["id"]),
                    index=i + 1,
                    label=safe_name(v.get("label")),
                    direct=v["direct_allowed"],
                    protocols=v["protocols"],
                    windows=rows,
                    stale=bool(result and not valid),
                )
            )
        return dict(
            profiles=profiles,
            wans=data["wans"][:16],
            running=bool(runtime.get("job", {}).get("running")),
            revision=str(data["revision"]),
            readonly=bool(data.get("read_only")),
        )

    def check(self, request):
        require(self.cfg["write"], 403, "readonly")
        require(not self.b._update_maintenance_active(), 503, "maintenance")
        require(
            isinstance(request, dict) and set(request) == {"op", "revision", "args"}
        )
        op, args = request["op"], request["args"]
        require(isinstance(op, str) and op in ACTIONS and isinstance(args, dict))
        fields, view, policy = ACTIONS[op]
        mode = self.mode()
        require(mode == "advanced" or not op.startswith(ADVANCED), 403, "mode")
        required = set(fields.split())
        if view == "list" and "page" in args:
            required.add("page")
        require(set(args) == required)
        for key, value in args.items():
            if key == "protocols":
                require(
                    isinstance(value, list)
                    and 1 <= len(value) <= 3
                    and all(v in PROTOS for v in value)
                    and len(set(value)) == len(value)
                )
            else:
                require(
                    isinstance(value, str)
                    and len(value)
                    <= (32768 if key in ("content", "key", "import_payload") else 512)
                )
            if key in ("type", "target_protocol"):
                require(value in PROTOS or (not value and op == "pool_probe"))
            if key in ("target_list", "source_list", "list_name", "target_route"):
                require(value in FILES)
            if key == "command":
                require(value in COMMANDS)
            if key == "proxy_type":
                require(value in PROTOS + ("none",))
            if key == "app_mode":
                require(value in ("advanced", "simple", "web_only"))
            if key == "content":
                require(list_safe(value))
            if key == "paused" and op == "proxy_pause":
                require(value in ("0", "1", "2"))
            elif key in ("add_check", "direct_allowed", "paused", "send_router_hwid"):
                require(value in ("0", "1"))
            if key == "url":
                require(
                    address(value)
                    or (op == "custom_check_add" and args.get("preset") and not value)
                )
            if key == "label":
                require(len(value) <= 64 and not re.search(r"[:/@<>\x00-\x1f]", value))
            if key in ("preset", "service_key") and value:
                require(
                    value in {v["id"] for v in self.catalog()}
                    or value == "all"
                    and op in ("append_socialnet", "remove_socialnet")
                )
        if op in ("pool_import", "install"):
            validate_input(op, args)
        if op == "call_learning":
            c = self.b._telegram_call_learning_snapshot()
            require(
                mode == "advanced" and c.get("enabled") and c.get("auto_enabled"),
                403,
                "mode",
            )
            require(bool(c.get("paused")) != (args["paused"] == "1"), 409, "changed")
        if op == "service_route_apply":
            require(args["service_key"] in {v["id"] for v in self.catalog()})
            if args["add_check"] == "0":
                policy = "W"
        if op == "service_route_apply" and args["add_check"] == "1":
            require(
                args["service_key"] in {v["id"] for v in self.catalog() if v["preset"]}
            )
        if op == "pool_probe_cancel":
            require(self.b._get_pool_probe_progress().get("running"), 409, "changed")
        if op == "pool_resume":
            require(self.b._has_pool_probe_resume_payload(), 409, "changed")
        if op == "pool_probe" and (
            self.b._has_pool_probe_resume_payload()
            or self.b._get_pool_probe_progress().get("running")
        ):
            require(False, 409, "busy")
        if op == "service_profile_apply":
            require(args["profile_id"] in PROFILES)
        if op == "route_list_move":
            require(args["source_list"] != args["target_list"])
        if op.endswith("/run") or op.endswith("/remove"):
            require(args["revision"] == request["revision"], 409, "changed")
        if op == "route_diagnostics/save":
            require(
                args["revision"] == request["revision"]
                and (
                    args["device"] == "router"
                    or re.fullmatch(r"[0-9.]{7,15}", args["device"])
                )
            )
        if op not in ("pool_probe_cancel", "route_diagnostics/cancel"):
            self.check_memory(op, args)
        p = args.get("type") or "vless"
        page = args.get("page", "0")
        versions = self.file_versions() if view == "overlaps" else None
        snap = self.snapshot(
            view, dict(type=p, list_name=args.get("list_name"), page=page)
        )
        require(
            snap.get("revision") and snap["revision"] == request["revision"],
            409,
            "changed",
        )
        if op == "proxy_pause":
            target = {"0": "normal", "1": "off", "2": "telegram_only"}[args["paused"]]
            require(snap["proxy_revision"] and snap["proxy_mode"] != target, 409, "changed")
        if op == "route_intersections_resolve":
            require((snap.get("files") or 0) > 0, 409, "changed")
        require(not snap.get("readonly"), 409, "unavailable")
        form = {k: (v if isinstance(v, list) else [v]) for k, v in args.items()}
        form.pop("page", None)
        if op == "proxy_pause":
            form["proxy_revision"] = [snap["proxy_revision"]]
        if op == "save_unblock_list":
            file = args["list_name"]
            original = self.b._web_unblock_list_payload(file)["content"]
            require(
                self.digest(mode, file, original, page) == request["revision"],
                409,
                "changed",
            )
            _, keep = page_of_addresses(original, page)
            form["content"] = ["\n".join([*keep, args["content"]])]
        if "key_id" in args:
            active = self.b._load_current_keys()
            pool = self.b._load_key_pools().get(p, [])
            matches = [k for k in pool if self.digest(p, k) == args["key_id"]]
            require(len(matches) == 1 and matches[0] != active.get(p), 409, "changed")
            short = self.b._hash_key(matches[0])[:12]
            require(
                sum(self.b._hash_key(k)[:12] == short for k in pool) == 1,
                409,
                "changed",
            )
            form["key_id"] = [short]
        if "subscription_id" in args:
            sources = (
                self.b._subscription_public_settings().get(p, {}).get("sources") or []
            )
            form["subscription_id"] = [
                v["id"]
                for v in sources
                if self.digest(p, v["id"]) == args["subscription_id"]
            ]
            require(len(form["subscription_id"]) == 1, 409, "changed")
        if op == "route_intersections_keep":
            found = [
                (m["address"], group["routes"], group["traffic"])
                for group in snap["overlaps"] for m in group["samples"]
                if m.get("id") and m["id"] == args["member_id"]
                and args["target_protocol"] in group["routes"]
            ]
            require(len(found) == 1, 409, "changed")
            form["member"] = found[0]
            form["versions"] = versions
        if op == "custom_check_delete":
            form["id"] = [
                v["id"]
                for v in self.b._load_custom_checks()
                if self.digest(v["id"]) == args["id"]
            ]
            require(len(form["id"]) == 1, 409, "changed")
        if view == "diagnostics" and "profile_id" in args:
            form["profile_id"] = [
                v["id"]
                for v in self.b._route_diagnostics().store.snapshot()["profiles"]
                if self.digest(v["id"]) == args["profile_id"]
            ]
            require(len(form["profile_id"]) == 1, 409, "changed")
        return policy, form

    def prepare(self, sid, request):
        level, _ = self.check(request)
        label = {
            "install": "Установить ключ",
            "pool_import": "Импорт в пул",
            "proxy_pause": "Прокси домашней сети",
            "call_learning": "Автообучение звонков",
            "command": "Сервисная команда",
            "pool_delete": "Удалить ключ",
            "pool_clear": "Очистить пул",
            "set_app_mode": "Режим программы",
            "service_route_apply": "Маршрут и проверка",
            "service_profile_apply": "Профиль маршрутов",
            "save_unblock_list": "Сохранить список",
            "route_list_move": "Перенести список",
            "route_intersections_resolve": "Собрать пересечения",
            "route_intersections_keep": "Исправить один активный IP",
            "append_socialnet": "Добавить набор",
            "remove_socialnet": "Удалить набор",
            "custom_check_add": "Добавить проверку",
            "custom_check_delete": "Удалить проверку",
            "custom_checks_to_list": "Добавить в список",
            "pool_subscription_remove": "Убрать подписку",
            "route_diagnostics/save": "Сохранить профиль диагностики",
            "route_diagnostics/remove": "Удалить профиль диагностики",
        }.get(request["op"], request["op"])
        return self.access.prepare(sid, request, level, label)

    def apply_member(self, request):
        # Share the scheduler workspace. Never evict a current owner or
        # touch any files in an existing directory.
        lock = DEDUPE_LOCK
        try:
            os.mkdir(lock, 0o700)
        except FileExistsError:
            require(False, 409, "busy")
        owned = os.stat(lock, follow_symlinks=False)
        try:
            _, form = self.check(request)
            require(os.path.samestat(owned, os.stat(lock, follow_symlinks=False)), 409, "busy")
            return self.keep_member(form)
        finally:
            if os.path.samestat(owned, os.stat(lock, follow_symlinks=False)):
                os.rmdir(lock)

    def perform(self, request):
        b = self.b
        require(b.mutation_gate.acquire(blocking=False), 409, "busy")
        try:
            if isinstance(request, dict) and request.get("op") == "route_intersections_keep":
                require(self.cfg["write"], 403, "readonly")
                return self.apply_member(request)
            _, form = self.check(request)
            operation = request["op"]
            if operation == "pool_resume":
                started, _ = b._resume_cancelled_pool_probe("запроса Mini App")
                require(started, 409, "busy")
                return "accepted"
            if operation == "call_learning":
                paused = form["paused"] == ["1"]
                b._pause_call_learning(paused)
                b._record_event(
                    action="call_learning_pause" if paused else "call_learning_resume",
                    source="mini",
                    service="telegram",
                )
                return "done"
            ctx = b._web_action_context()
            if operation in ("pool_apply", "install") and callable(
                ctx.get("apply_manual_key")
            ):
                apply = ctx["apply_manual_key"]
                ctx["apply_manual_key"] = lambda *a, **kw: apply(
                    *a, **dict(kw, source="mini")
                )
            # Avoid expensive HTML renders and child processes for hidden legacy response fields.
            ctx.update(
                mini=True,
                service_routes_payload=lambda: {},
                web_pool_snapshot=lambda *a, **kw: {},
                record_event=lambda *a, **kw: b._record_event(
                    *a, **dict(kw, source="mini")
                ),
            )
            if operation in ("pool_clear", "pool_delete"):
                ctx.update(
                    clear_pool=partial(b._clear_pool, preserve_active=True),
                    delete_pool_key=partial(b._delete_pool_key, preserve_active=True),
                )
            result = b._web_post_actions().dispatch(ctx, "/" + operation, form)
            require(result and result.get("success") is True, 409, "failed")
            if operation == "pool_probe":
                require(
                    result.get("extra", {}).get("pool_probe_started"), 409, "failed"
                )
            if operation == "pool_probe_cancel":
                require(
                    result.get("extra", {}).get("pool_probe_cancelled"), 409, "changed"
                )
            if operation == "save_unblock_list":
                from unblock_lists import normalize_unblock_list

                actual = b._web_unblock_list_payload(form["list_name"][0])["content"]
                require(
                    normalize_unblock_list(actual)
                    == normalize_unblock_list(form["content"][0]),
                    409,
                    "unknown",
                )
            if operation == "install":
                require(
                    (b._load_current_keys().get(form["type"][0]) or "").strip()
                    == form["key"][0].strip(),
                    409,
                    "unknown",
                )
            if operation == "pool_apply":
                p = request["args"]["type"]
                current = b._load_current_keys().get(p)
                require(
                    current and self.digest(p, current) == request["args"]["key_id"],
                    409,
                    "unknown",
                )
            if operation in (
                "service_route_apply",
                "service_profile_apply",
                "save_unblock_list",
                "route_intersections_resolve",
                "route_list_move",
                "append_socialnet",
                "remove_socialnet",
            ):
                self.route_cache = self.overlap_cache = None
            if operation == "service_route_apply":
                item = next(
                    (
                        v
                        for v in self.assignments()
                        if v["id"] == form["service_key"][0]
                    ),
                    {},
                )
                require(
                    form["target_protocol"][0] in item.get("complete_protocols", ()),
                    409,
                    "unknown",
                )
            if operation == "set_app_mode" and not self.enabled():
                self.access.revoke()
            if operation == "service_route_apply" and result.get("extra", {}).get(
                "partial"
            ):
                return "partial"
            return (
                "accepted"
                if operation in ("command", "pool_probe", "route_diagnostics/run")
                else "done"
            )
        finally:
            b.mutation_gate.release()
