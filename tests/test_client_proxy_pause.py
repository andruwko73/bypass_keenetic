"""No router access. Exercise the actual command handler with a fake hook."""
import ast
from types import SimpleNamespace
from pathlib import Path
import pytest

from test_mini_app import fixture, Refusal, web_post_actions


def handlers(results=()):
    tree = ast.parse((Path(__file__).parents[1] / "app/bot.py").read_text("utf8"))
    tree.body = [n for n in tree.body if isinstance(n, ast.FunctionDef)
                 and n.name in ("_client_proxy_paused", "_set_client_proxy_paused")]
    log, events, state = [], [], set()
    queue = iter(results)

    def run(cmd, **kw):
        assert cmd[:2] == ["/bin/sh", "/opt/etc/ndm/netfilter.d/100-redirect.sh"]
        assert kw["timeout"] <= 40 and not kw.get("shell")
        log.append(cmd[-1])
        rc = next(queue, 0)
        if not rc:
            if cmd[-1] == "--pause-proxy":
                state.add("/opt/etc/bypass-proxy.paused")
            else:
                assert cmd[-1] == "--resume-proxy"
                state.clear()
        return SimpleNamespace(returncode=rc)

    ns = dict(
        os=SimpleNamespace(path=SimpleNamespace(isdir=state.__contains__)),
        subprocess=SimpleNamespace(run=run, DEVNULL=None, TimeoutExpired=TimeoutError),
        _record_event=lambda **entry: events.append(entry),
        _get_web_command_state=lambda: {},
        _update_maintenance_active=lambda: False,
    )
    exec(compile(tree, "bot.py", "exec"), ns)
    ctx = dict(set_client_proxy_paused=ns["_set_client_proxy_paused"],
               client_proxy_paused=ns["_client_proxy_paused"])
    return ctx, log, events


def test_web_explicit_target_and_duplicate():
    ctx, log, events = handlers()
    def post(*args):
        return web_post_actions.dispatch(ctx, "/proxy_pause", {"paused": list(args)})
    for invalid in ((), ("1","0"), ("2",), ("on",)):
        assert not post(*invalid)["success"]
    assert post("1")["extra"]["proxy_paused"] is True
    assert not post("1")["success"]
    assert post("0")["extra"]["proxy_paused"] is False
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
