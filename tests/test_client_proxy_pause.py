"""No router access. Exercise the actual command handler with a fake hook."""
import ast
import os
from types import SimpleNamespace
from pathlib import Path
import pytest

from test_mini_app import fixture, Refusal, web_post_actions


def handlers(results=()):
    tree = ast.parse((Path(__file__).parents[1] / "app/bot.py").read_text("utf8"))
    tree.body = [n for n in tree.body if isinstance(n, ast.FunctionDef)
                 and n.name in ("_client_proxy_paused", "_set_client_proxy_paused", "_client_proxy_state")]
    log, events, state = [], [], set()
    queue = iter(results)

    def run(cmd, **kw):
        assert cmd[:2] == ["/bin/sh", "/opt/etc/ndm/netfilter.d/100-redirect.sh"]
        assert kw["timeout"] <= 40 and not kw.get("shell")
        log.append(cmd[-1])
        rc = next(queue, 0)
        if not rc:
            if cmd[-1] == "--telegram-only":
                state.update(("/opt/etc/bypass-proxy.paused", "/opt/etc/bypass-proxy.paused/telegram"))
            elif cmd[-1] == "--pause-proxy":
                state.discard("/opt/etc/bypass-proxy.paused/telegram")
                state.add("/opt/etc/bypass-proxy.paused")
            else:
                assert cmd[-1] == "--resume-proxy"
                state.clear()
        return SimpleNamespace(returncode=rc)

    ns = dict(
        os=SimpleNamespace(urandom=os.urandom, path=SimpleNamespace(isdir=state.__contains__, isfile=state.__contains__)),
        _proxy_epoch='initial',
        subprocess=SimpleNamespace(run=run, DEVNULL=None, TimeoutExpired=TimeoutError),
        _record_event=lambda **entry: events.append(entry),
        _get_web_command_state=lambda: {},
        _update_maintenance_active=lambda: False,
    )
    exec(compile(tree, "bot.py", "exec"), ns)
    ctx = dict(client_proxy_state=ns["_client_proxy_state"], set_client_proxy_paused=ns["_set_client_proxy_paused"],
               client_proxy_paused=ns["_client_proxy_paused"])
    return ctx, log, events


def test_web_explicit_target_and_duplicate():
    ctx, log, events = handlers()
    def post(*args):
        return web_post_actions.dispatch(ctx, "/proxy_pause", {"paused": list(args), "proxy_revision": [ctx["client_proxy_state"]()["proxy_revision"]]})
    for invalid in ((), ("1","0"), ("3",), ("on",)):
        assert not post(*invalid)["success"]
    old = ctx["client_proxy_state"]()["proxy_revision"]
    assert post("1")["extra"]["proxy_paused"] is True
    assert not post("1")["success"]
    assert post("0")["extra"]["proxy_paused"] is False
    stale = web_post_actions.dispatch(ctx, "/proxy_pause", {"paused":["1"], "proxy_revision":[old]})
    assert not stale["success"]
    assert log == ["--pause-proxy", "--resume-proxy"]
    assert [e["source"] for e in events] == ["web", "web"]


@pytest.mark.parametrize("code,expected", [(1, ["--pause-proxy", "--resume-proxy"]), (75, ["--pause-proxy"])])
def test_no_false_success(code, expected):
    ctx, log, events = handlers((code, 0))
    assert not ctx["set_client_proxy_paused"](True, "web")[0]
    assert not ctx["client_proxy_paused"]()
    assert log == expected and not events


def test_mini_stale_request_and_readonly():
    ctx, log, events = handlers()
    bot, access, api = fixture()
    bot._client_proxy_state = ctx["client_proxy_state"]
    bot._client_proxy_paused = ctx["client_proxy_paused"]
    bot._web_action_context = lambda: dict(ctx)
    for target in (True, False):
        snap = api.snapshot("overview", {})
        req = dict(op="proxy_pause", args={"paused": str(int(target))}, revision=snap["revision"])
        api.cfg["write"] = False
        with pytest.raises(Refusal):
            api.perform(req)
        api.cfg["write"] = True
        assert api.check(req)[0] == "H"
        assert api.perform(req) == "done"
        assert api.snapshot("overview", {})["proxy_paused"] is target
        with pytest.raises(Refusal):
            api.check(req)
    assert log == ["--pause-proxy", "--resume-proxy"]
    assert [e["source"] for e in events] == ["mini", "mini"]


@pytest.mark.parametrize("proto", ["vless", "vless2", "vmess", "shadowsocks", "trojan", "hysteria2"])
def test_telegram_route_subset(tmp_path, proto):
    from dns_route_generator import ROUTE_FILES, telegram_policy, render, telegram_plan
    import service_catalog
    routes = {name: "" for _, name in ROUTE_FILES}
    routes[dict(ROUTE_FILES)[proto]] = "\n".join(service_catalog.service_route_entries("telegram") + [
        "other.example", "youtube.com", "tinkoff.ru", "acdn.tinkoff.ru", "91.0.0.0/8"])
    path = dict(ROUTE_FILES)[proto]
    routes[path] = "\n".join("DOMAIN-SUFFIX,telegram.org,proxy" if line == "telegram.org" else line
                             for line in routes[path].splitlines())
    assert "DOMAIN-SUFFIX,telegram.org,proxy" in routes[path]
    owner, domains, nets = telegram_policy(routes)
    assert owner == proto and "telegram.org" in domains
    assert not (domains & {"youtube.com","tinkoff.ru","acdn.tinkoff.ru","other.example"})
    assert "91.0.0.0/8" not in map(str, nets)
    out = tmp_path / "dns"
    out.write_bytes(render(routes, owner="vless", selective=True))
    for n, s in routes.items():
        (tmp_path / n).write_text(s, encoding="utf8")
    telegram_plan(dict(UNBLOCK_DIR=str(tmp_path), DNSMASQ_OUTPUT_FILE=str(out)))
    routes[next(n for p, n in ROUTE_FILES if p != proto)] = "telegram.org"
    assert not telegram_policy(routes)[0]
    assert not telegram_policy(dict.fromkeys(routes, ""))[0]


def test_selective_confirmation_and_recovery():
    from io import StringIO
    from dns_route_generator import ROUTE_FILES
    from service_catalog import service_route_entries
    ctx, log, events = handlers((0, 1, 0, 0, 0, 0, 0))
    ns = ctx['set_client_proxy_paused'].__globals__
    route = dict(ROUTE_FILES)['vless2']
    entries = "\n".join(service_route_entries('telegram'))
    ns['open'] = lambda name, **kw: StringIO(entries if name.endswith('/' + route) else '')
    ns['_load_current_keys'] = lambda: {}
    command = ctx['set_client_proxy_paused']
    assert not command('telegram_only', 'web')[0] and not log
    ns['_load_current_keys'] = lambda: {'vless2': 'test'}
    bot, access, api = fixture()
    bot._client_proxy_state = ctx['client_proxy_state']
    bot._client_proxy_paused = ctx['client_proxy_paused']
    bot._web_action_context = lambda: dict(ctx)
    req = dict(op='proxy_pause', args={'paused': '2'}, revision=api.snapshot('overview', {})['revision'])
    assert api.check(req)[0] == 'H' and api.perform(req) == 'done'
    with pytest.raises(Refusal):
        api.check(req)
    assert not command('off', 'web')[0]
    assert log == ['--telegram-only', '--pause-proxy', '--telegram-only']
    assert ctx['client_proxy_state']()['proxy_mode'] == 'telegram_only'
    for target in ('off', 'telegram_only', 'normal', 'off', 'normal'):
        assert command(target, 'web')[0]
        assert ctx['client_proxy_state']()['proxy_mode'] == target
    assert len(events) == 6
