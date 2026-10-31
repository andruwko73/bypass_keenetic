"""Offline rendering and real nested shell startup regressions."""
import ast
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))
import web_status_runtime


@pytest.mark.parametrize('details', [True, False])
def test_real_placeholder_and_nested_active_fallback_are_offline(details):
    source = (ROOT / 'app/bot.py').read_text(encoding='utf-8')
    names = {'_placeholder_status_snapshot', '_active_mode_status_snapshot_from_base',
             '_build_web_status', '_placeholder_web_status_snapshot'}
    nodes = [n for n in ast.parse(source).body if isinstance(n, ast.FunctionDef) and n.name in names]
    assert len(nodes) == len(names)
    env = {
        'proxy_mode': 'none', 'PROXY_PROTOCOLS': ('vless', 'vless2'),
        'PROXY_LOCAL_PORTS': {'vless': 10811}, 'web_status_runtime': web_status_runtime,
        'pool_probe_lock': threading.Lock(),
        '_telegram_state_label': lambda: 'ready', '_last_proxy_disable_reason': lambda: '',
        '_placeholder_protocol_statuses': lambda _: {}, '_load_key_probe_cache': lambda: {},
        '_load_custom_checks': lambda: [], '_service_route_summary': lambda: {},
        '_load_light_service_route_states': lambda: {}, '_ordered_protocol_items': lambda _: [],
        '_check_socks5_handshake': forbidden_probe, 'check_telegram_api': forbidden_probe,
        '_is_transient_telegram_api_failure': lambda _: False,
    }
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(ROOT / 'app/bot.py'), 'exec'), env)
    result = env['_placeholder_status_snapshot']({}, include_pool_details=details)
    assert result['web']['api_status'] == web_status_runtime.telegram_api_refresh_message()


def forbidden_probe(*args, **kwargs):
    raise AssertionError('HTML rendering attempted a network probe')


@pytest.mark.parametrize('mode', ['none', 'vless', 'vless2', 'vmess', 'trojan', 'shadowsocks', 'hysteria2'])
@pytest.mark.parametrize('protocols', [None, {}, {'unrelated': {'api_ok': True}}])
def test_uncached_render_never_probes(mode, protocols):
    value = web_status_runtime.build_web_status_snapshot(
        state_label='ready', proxy_mode=mode, protocols=protocols,
        ports={mode: 10811}, check_socks5=forbidden_probe,
        check_telegram_api=forbidden_probe, is_transient=lambda _: False,
        fallback_reason='preserved',
    )
    assert value['api_status'] == web_status_runtime.telegram_api_refresh_message()
    assert value['fallback_reason'] == 'preserved'
    assert value['socks_details'] == ''


@pytest.mark.parametrize('ok', [True, False, None])
def test_saved_status_is_not_replaced_with_fabricated_success(ok):
    value = web_status_runtime.build_web_status_snapshot(
        state_label='ready', proxy_mode='vless',
        protocols={'vless': {'endpoint_ok': True, 'endpoint_message': 'saved', 'api_ok': ok}},
        ports={'vless': 10811}, check_socks5=forbidden_probe,
        check_telegram_api=forbidden_probe, is_transient=lambda _: False,
        fallback_reason='',
    )
    assert value['socks_details'] == 'saved'
    assert value['api_status'].startswith('✅') == (ok is True)


def function(name, path):
    source = (ROOT / path).read_text(encoding='utf-8')
    return re.search(r'^' + name + r'\(\) \{\n.*?^\}', source, re.M | re.S).group(0)


@pytest.mark.parametrize('ready_on', [0, 1, 2])
def test_startup_retries_are_bounded_despite_nested_network_counter(ready_on):
    bash = r'C:\Program Files\Git\bin\bash.exe' if os.name == 'nt' else shutil.which('bash')
    assert bash and Path(bash).is_file(), 'POSIX shell required'
    harness = '''set -eu
load_runtime_guard() { :; }
bypass_clear_stale_main_lock() { :; }
bypass_runtime_network_ready() { return 0; }
bypass_capture_bot_start_failure() { :; }
sleep() { :; }
write_cli_update_status() { :; }
bypass_wait_application_ready() {
    checks=$((checks + 1))
    printf 'CHECK %s\n' "$checks"
    [ "$ready_on" -eq "$checks" ]
}
BOT_SERVICE_PATH=/bin/true
BOT_RUNTIME_DIR=/nonexistent-fixture
BOT_MAIN_PATH=/nonexistent-fixture/main.py
BYPASS_IPSET_BOOT_SCRIPT=/nonexistent-fixture/ipset
BYPASS_REDIRECT_SCRIPT=/nonexistent-fixture/redirect
checks=0
'''
    harness += f'ready_on={ready_on}\n'
    harness += function('bypass_apply_runtime_network_rules', 'app/update_runtime_guard.sh') + '\n'
    harness += function('start_updated_bot_transactionally', 'script.sh') + '\n'
    harness += 'if start_updated_bot_transactionally; then echo SUCCESS; else echo FAILED; fi\n'
    result = subprocess.run([bash, '--noprofile', '--norc'], input=harness,
                            text=True, capture_output=True, timeout=8)
    assert result.returncode == 0, result.stderr
    assert result.stdout.count('CHECK ') == (ready_on or 2)
    assert ('SUCCESS' in result.stdout) == bool(ready_on)
