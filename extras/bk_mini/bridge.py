"""Narrow projection over the existing bot. No template HTML or free-form logs."""

import math
import os
import re
import subprocess
import time
from functools import partial
from urllib.parse import urlsplit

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
)
READS = (
    "overview",
    "pools",
    "subscriptions",
    "checks",
    "routes",
    "list",
    "journal",
    "health",
    "diagnostics",
    "operations",
    "calls",
    "commands",
    "access",
)
# operation -> required form fields, snapshot to guard, authority
ACTIONS = {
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
    "flash_free_kb",
    "flash_total_kb",
    "flash_used_kb",
)
EVENTS = (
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


def list_safe(body):
    # Lists may include manually pasted URLs, authentication fields or comments.
    # If we cannot safely display the exact text, do not send a partial editable file.
    return len(body.encode()) <= 32768 and all(
        not line.strip()
        or re.fullmatch(r"[\w.*:/-]{1,255}", line.strip())
        and "://" not in line
        for line in body.splitlines()
    )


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
            return self.health()
        if name == "commands":
            active = bool(b._dns_override_enabled())
            return dict(dns=active, revision=opaque(mode, active, b.APP_VERSION_LABEL))
        if name == "overview":
            proxy = select(b.proxy_mode, PROTOS, "none")
            data = dict(
                version=b.APP_VERSION_LABEL,
                mode=mode,
                proxy=proxy,
                ready=bool(b.bot_ready),
                polling=bool(b.bot_polling),
                write=self.cfg["write"],
                health=self.health(),
                operation=self.snapshot("operations", {}),
            )
            if not b._update_maintenance_active():
                current = b._load_current_keys()
                data.update(
                    active={p: bool(current.get(p)) for p in PROTOS},
                    revision=opaque(mode, proxy, current, b.bot_ready),
                )
                data["routes"] = self.routes(False)["items"]
            return data
        if name == "journal":
            entries = []
            for e in b._event_history_snapshot(limit=50):
                entries.append(
                    dict(
                        event=select(
                            e.get("action") or e.get("event"), EVENTS, "event"
                        ),
                        ts=number(e.get("ts") or e.get("timestamp")),
                        source=select(
                            e.get("source"),
                            ("telegram", "web", "mini", "auto"),
                            "system",
                        ),
                        proto=select(e.get("protocol"), PROTOS),
                    )
                )
            return dict(events=entries)
        if name == "calls":
            c = b._telegram_call_learning_snapshot()
            return dict(
                enabled=bool(c.get("enabled")),
                auto=bool(c.get("auto_enabled")),
                added=len(c.get("added") or []),
                candidates=len(c.get("candidates") or []),
            )
        if name == "diagnostics":
            return self.diagnostics()
        if name == "routes":
            return self.routes(True)
        if name == "list":
            file = info.get("list_name")
            require(file in FILES)
            body = b._web_unblock_list_payload(file)["content"]
            safe = list_safe(body)
            return dict(
                file=file,
                content=body if safe else "",
                local=not safe,
                revision=opaque(mode, file, body),
            )
        require(mode == "advanced", 403, "mode")
        if name == "subscriptions":
            sources = (
                b._subscription_public_settings().get(proto, {}).get("sources") or []
            )
            rows = [
                dict(
                    id=opaque(proto, v["id"]),
                    count=number(v.get("key_count")),
                    hwid=bool(v.get("hwid_enabled")),
                    last=number(v.get("last_success_at")),
                    error=bool(v.get("last_error")),
                )
                for v in sources[:64]
            ]
            return dict(rows=rows, revision=opaque(mode, proto, sources))
        if name == "checks":
            checks = b._load_custom_checks()
            return dict(
                rows=[dict(id=opaque(v["id"])) for v in checks[:64]],
                presets=self.catalog(),
                revision=opaque(mode, checks, self.file_versions()),
            )
        return self.pool(proto, info)

    def health(self):
        h = self.b._router_health_snapshot(compact=True)
        state = select(
            h.get("memory_state"), ("normal", "economy", "warning", "danger"), "unknown"
        )
        # The background RSS limit is advisory for interactive actions.
        blocked = state in ("warning", "danger") or (
            state == "unknown" and bool(h.get("memory_guard_active"))
        )
        available, slow = (
            number(h.get("available_kb")),
            number(h.get("memory_slow_available_kb")),
        )
        return dict(
            {k: number(h.get(k)) for k in HEALTH},
            memory=state,
            pressure=blocked,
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

    def check_memory(self):
        # A web snapshot can be stale. For writes verify the two blocking
        # conditions directly via /proc, without probing the network.
        h = self.health()
        if h["memory"] == "unknown" or not hasattr(self.b, "router_health"):
            require(not h["pressure"], 503, "memory")
            return
        from router_health_runtime import classify_memory_pressure

        available = self.b._available_memory_kb()
        rss = self.b._process_rss_kb()
        if not available or not rss:
            require(not h["pressure"] and not h["stale"], 503, "unavailable")
            return
        live = classify_memory_pressure(
            available_kb=available,
            bot_rss_kb=rss,
            guard_program_rss_kb=0,
            limits=self.b.router_health.memory_limits,
        )
        require(live["state"] not in ("warning", "danger"), 503, "memory")

    def pool(self, proto, info):
        b = self.b
        active = b._load_current_keys()
        pools = b._key_pools_read_snapshot(active)
        values = pools.get(proto, [])
        cache = b._load_key_probe_cache()
        web = b._key_pool_web()
        checks = b._load_custom_checks()[:32]
        rows = []
        for i, value in enumerate(values, 1):
            r = cache.get(b._hash_key(value)) or {}
            state = lambda field: select(
                web.web_probe_state(r, field), ("ok", "warn", "fail"), "unknown"
            )
            rows.append(
                dict(
                    id=self.digest(proto, value),
                    index=i,
                    active=active.get(proto) == value,
                    tg=state("tg_ok"),
                    yt=state("yt_ok"),
                    score=number(web.web_probe_quality_score(r)),
                    ms=number(r.get("tg_latency_ms")),
                    mb=number(r.get("yt_throughput_mbps")),
                    ts=number(r.get("ts")),
                )
            )

        def details(row):
            if row is not None:
                probe = cache.get(b._hash_key(values[row["index"] - 1])) or {}
                states = web.web_custom_probe_states(probe, checks)
                row["extra"] = [
                    select(states.get(v.get("id")), ("ok", "warn", "fail"), "unknown")
                    for v in checks
                ]
            return row

        revision = self.digest("advanced", proto, values, active)
        term = str(info.get("q", ""))[:20].strip()
        status = info.get("filter")

        def matches(row):
            pair = row["tg"], row["yt"]
            if term and term not in str(row["index"]):
                return False
            if status == "unknown":
                return not row["ts"]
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

        filtered = [r for r in rows if not r["active"] and matches(r)]
        filtered.sort(key=rank)
        offset = int(info.get("offset", 0))
        require(0 <= offset <= 100000)
        return dict(
            current=details(next((r for r in rows if r["active"]), None)),
            rows=[details(r) for r in filtered[offset : offset + 25]],
            count=len(filtered),
            counts=[len(pools.get(p, [])) for p in PROTOS],
            revision=revision,
        )

    def catalog(self):
        return [
            dict(
                id=v["id"],
                label=v["label"],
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

    def routes(self, full):
        signature = self.file_versions()
        cached = self.route_cache
        if cached and cached[0] == signature:
            items = cached[1]
        else:
            states = self.b._sanitize_light_service_route_states(
                self.b._service_route_summary()
            )
            items = [
                dict(item, **states.get(item["id"], {})) for item in self.catalog()
            ]
            self.route_cache = (signature, items)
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

    def intersections(self, signature):
        # The HTML helper can schedule changes. The two read-only analyses
        # below never trigger repair and keep dynamic sets out of file moves.
        import route_intersections as ri

        key = (signature, ri.runtime_ipset_signature())
        cached = self.overlap_cache
        if cached and cached[0] == key and time.monotonic() - cached[1] < 10:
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
        details = [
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
            overlaps=details,
            truncated=bool(
                static.get("truncated")
                or len(issues) >= ri.MAX_ISSUES
                or (files or 0) >= ri.MAX_ISSUES
            ),
        )
        self.overlap_cache = (key, time.monotonic(), result)
        return result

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
        require(set(args) == set(fields.split()))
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
                    and len(value) <= (32768 if key == "content" else 512)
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
            if key in ("add_check", "direct_allowed"):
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
            self.check_memory()
        p = args.get("type") or "vless"
        snap = self.snapshot(view, dict(type=p, list_name=args.get("list_name")))
        require(
            snap.get("revision") and snap["revision"] == request["revision"],
            409,
            "changed",
        )
        if op == "route_intersections_resolve":
            require((snap.get("files") or 0) > 0, 409, "changed")
        require(not snap.get("local") and not snap.get("readonly"), 403, "local")
        form = {k: (v if isinstance(v, list) else [v]) for k, v in args.items()}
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
        return self.access.prepare(sid, request, level, request["op"])

    def perform(self, request):
        b = self.b
        require(b.mutation_gate.acquire(blocking=False), 409, "busy")
        try:
            _, form = self.check(request)
            operation = request["op"]
            if operation == "pool_resume":
                started, _ = b._resume_cancelled_pool_probe("запроса Mini App")
                require(started, 409, "busy")
                return "accepted"
            ctx = b._web_action_context()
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
            if operation == "pool_apply":
                p = request["args"]["type"]
                current = b._load_current_keys().get(p)
                require(
                    current and self.digest(p, current) == request["args"]["key_id"],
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
