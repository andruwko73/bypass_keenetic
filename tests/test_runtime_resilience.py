"""Offline failure cases for low-memory service operation."""
from contextlib import nullcontext
import os
from pathlib import Path
import shutil
import subprocess
import sys
import threading

import pytest

APP = Path(__file__).resolve().parents[1] / 'app'
sys.path.insert(0, str(APP))
import failover_services
import probe_cache
import router_metrics
import system_command_runtime as commands

ash = pytest.mark.skipif(not shutil.which('busybox') or sys.platform == 'win32',
                         reason='Linux BusyBox required')


def test_restart_interval_survives_process_replacement(tmp_path):
    p = tmp_path / 'restart'

    def claim(t, boot='first'):
        return router_metrics.claim_memory_restart(1800, path=p, now=t, boot=boot)

    assert claim(1000)
    for age in (299, 360, 1799):
        assert not claim(1000 + age)
    assert claim(2800)
    assert claim(350, 'second')
    p.write_text('broken')
    assert not claim(351, 'second')
    assert claim(2152, 'second')


def test_failed_mode_preserves_previous_private_file(tmp_path, monkeypatch):
    src, dest = tmp_path / 'source', tmp_path / 'dest'
    src.write_text('next')
    dest.write_text('old')
    with monkeypatch.context() as m:
        def fail(*args):
            raise OSError('filesystem error')
        m.setattr(os, 'chmod', fail)
        with pytest.raises(OSError):
            commands._restore_backup_file(src, dest, 0o600)
    assert dest.read_text() == 'old' and len(list(tmp_path.iterdir())) == 2
    assert commands._restore_backup_file(src, dest, 0o600)
    assert dest.read_text() == 'next'
    if os.name == 'posix':
        assert dest.stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize('failure', ['lock', 'save'])
def test_retry_batch_in_order(monkeypatch, failure):
    seen = []
    def fail(*a):
        raise OSError('storage unavailable')

    monkeypatch.setattr(probe_cache, 'key_probe_cache_transaction', nullcontext)
    monkeypatch.setattr(probe_cache, 'load_key_probe_cache', dict)
    monkeypatch.setattr(probe_cache, 'update_key_probe_cache_entry',
                        lambda cache, p, k, **kw: cache.update({k: kw['now']}) or True)
    monkeypatch.setattr(probe_cache, 'save_key_probe_cache', lambda cache: seen.append(list(cache)))
    batch = probe_cache.KeyProbeBatchRecorder()
    batch.record('vless', 'one', True, False)
    with monkeypatch.context() as m:
        m.setattr(probe_cache, 'key_probe_cache_transaction' if failure == 'lock' else 'save_key_probe_cache', fail)
        with pytest.raises(OSError):
            batch.flush()
    batch.record('vless', 'two', True, True)
    assert batch.flush() and not batch.flush()
    assert seen == [['one', 'two']]


def test_stalled_worker_fallback_budget(monkeypatch):
    lock = threading.Lock()
    monkeypatch.setattr(failover_services, '_active_probe_lock', lock)
    monkeypatch.setattr(failover_services, '_active_probe_started', 100)
    monkeypatch.setattr(failover_services, '_last_isolated_probe', None)
    def claim(t):
        return failover_services.claim_stalled_probe_fallback(lambda: t)
    with lock:
        assert not claim(189)
        assert claim(190)
        assert not claim(489)
        assert claim(490)
    assert not claim(900)


def test_process_cursor_resets_on_reuse(monkeypatch):
    record = [0] * 20
    def sample(previous, tick, start, used, reaped):
        record[19], record[11], record[13] = start, used, reaped
        return router_metrics._process_snapshot('xray', 12, tick, previous)
    monkeypatch.setattr(router_metrics, 'read_proc_text',
                        lambda *a, **kw: '12 (name) ' + ' '.join(map(str, record)))
    monkeypatch.setattr(router_metrics, 'process_rss_kb', lambda pid: 10)
    first = sample(None, 1000, 10, 30, 0)
    next_sample = sample(first['cursor'], 1100, 10, 34, 5)
    assert next_sample['cpu_percent'] == 4
    assert next_sample['with_children'] == 9
    assert sample(next_sample['cursor'], 1200, 12, 99, 9)['cpu_percent'] == 0


def shell(body, directory):
    return subprocess.check_output(['busybox', 'ash', '-c', body], cwd=directory, text=True, timeout=8)


@ash
@pytest.mark.parametrize('rc', [0, 1, 127])
def test_no_false_success_stamp(tmp_path, rc):
    s = (APP / 'S99unblock').read_text()
    run = s[s.index('run_runtime_dedupe() {'):s.index('run_scheduler_loop() {')]
    result = shell(run + """
DEDUP_INTERVAL_SECONDS=60
acquire_runtime_dedupe_lock() { return 0; }
cleanup_runtime_dedupe_lock() { return 0; }
runtime_dedupe_due() { return 0; }
apply_vless_priority_domain_ips_if_due() { return 0; }
mark_runtime_dedupe_done() { echo success; }
run_service_runtime_dedupe() { return %s; }
run_runtime_dedupe
""" % rc, tmp_path)
    assert bool(result) == (rc == 0)


@ash
def test_interrupted_ipset_dump_and_same_length_edit(tmp_path):
    s = (APP / 'S99unblock').read_text()
    block = s[s.index('portable_stream_signature()'):s.index('priority_refresh_signature()')]
    result = shell(block + """
ROUTE_IPSET_SIGNATURE_SETS=test
ipset() { echo 'add test example'; return 1; }
if runtime_ipset_signature >/dev/null; then exit 9; fi
echo aa > route
route_content_signature route
echo bb > route
route_content_signature route
""", tmp_path).splitlines()
    assert len(result) == 2 and result[0] != result[1]


@ash
def test_redirect_delete_error_is_bounded(tmp_path):
    s = (APP / '100-redirect.sh').read_text()
    block = s[s.index('redirect_failed=0'):s.index('redirect_lock_acquired=0')]
    block += s[s.index('refresh_transparent_udp_quic_reject()'):s.index('refresh_udp_quic_reject_port()')]
    result = shell(block + """
iptables() {
    case "$1" in
        -C) return 0 ;;
        -D) echo failed; return 1 ;;
    esac
}
refresh_transparent_udp_quic_reject 4444 0
echo "$redirect_failed"
""", tmp_path)
    assert result.splitlines() == ['failed', 'failed', '1']


@ash
def test_redirect_skip_requires_identical_kernel_state(tmp_path):
    s = (APP / '100-redirect.sh').read_text()
    block = s[s.index('redirect_signature()'):s.index('cleanup_legacy_redirect_set()')]
    end = s[s.rindex('if [ "$redirect_failed" = 0 ]'):]
    test = tmp_path / 'hook'
    test.write_text("""#!/bin/sh
redirect_failed=0
redirect_state=stamp
REDIRECT_LOCK_DIR=.
UDP_POLICY_CONFIG=policy
UNBLOCK_DIR=.
ip() { echo br0; }
ipset() { echo 'create service hash:net'; }
dump_rules() { cat rules; }
""" + block.replace('iptables-save', 'dump_rules').replace('/proc/sys/net/netfilter/nf_conntrack_tcp_timeout_established', 'timeout') +
                    'echo mutation\n' + end)
    (tmp_path / 'timeout').write_text('3600')
    def call(value='abc', packets=0):
        rules = f'*nat\n:INPUT ACCEPT [{packets}:0]\n-A INPUT -j {value}\nCOMMIT\n'
        (tmp_path / 'rules').write_text(rules)
        return shell('busybox ash hook', tmp_path).strip()
    assert call() == 'mutation'
    assert not call(packets=23)
    assert call('changed') == 'mutation'
    (tmp_path / 'policy').write_text('edited')
    assert call('changed') == 'mutation'


def test_cached_web_reads_never_enter_active_probe():
    import ast
    import time

    calls = []
    cached = {}
    def network(*args, **kwargs):
        calls.append('network')
        return {'label': 'active'}
    def local(*args, **kwargs):
        return {'label': 'local'}
    def unchanged(status, **kwargs):
        return status

    env = dict(
        proxy_mode='vless', time=time, pool_probe_lock=threading.Lock(),
        status_snapshot_cache={}, STATUS_CACHE_TTL=60,
        _ordered_protocol_items=lambda keys: keys.items(),
        _load_custom_checks=list, _load_key_probe_cache=dict,
        _load_light_key_probe_cache=dict, _load_light_service_route_states=dict,
        _service_route_summary=dict, _light_youtube_route_protocol=lambda: 'vless2',
        _placeholder_protocol_statuses=lambda keys: {},
        _cached_protocol_status_for_key=local, _light_cached_protocol_status_for_key=local,
        _hash_key=lambda value: value, _cached_active_mode_protocol_status=lambda keys: None,
        _light_active_protocol_status_for_key=network, _protocol_status_for_key=network,
        _active_status_with_polling_evidence=unchanged,
        _store_active_mode_protocol_status=lambda *a: calls.append('written'),
        _build_web_status=lambda *a, **k: {},
        _status_snapshot_signature=lambda keys: 'same',
        _status_cached_snapshot=lambda *a: cached,
        _status_snapshot_has_custom_services=lambda s: True,
        _status_snapshot_has_pending_check=lambda s: True,
        _status_store_snapshot=lambda cache, sig, data, **kw: data,
        _write_runtime_log=lambda *a: calls.append('error'),
    )
    names = {'_cached_status_snapshot', '_active_mode_status_snapshot_from_base',
             '_placeholder_status_snapshot'}
    source = ast.parse((APP / 'bot.py').read_text(encoding='utf-8'))
    nodes = [n for n in source.body if isinstance(n, ast.FunctionDef) and n.name in names]
    exec(compile(ast.Module(body=nodes, type_ignores=[]), 'bot.py', 'exec'), env)
    keys = {'vless': 'fixture'}
    for details in (False, True):
        assert env['_placeholder_status_snapshot'](keys, include_pool_details=details)['protocols']['vless']['label'] == 'local'
    cached['protocols'] = {'vless': {'label': 'pending'}}
    assert env['_cached_status_snapshot'](keys)['protocols']['vless']['label'] == 'local'
    assert calls == []
    env['_active_mode_status_snapshot_from_base'](keys, cached, background_checks=True)
    assert calls == ['network', 'written']


def test_launcher_diagnostics_are_sanitized(monkeypatch):
    for args, expected in (
        (['python3', '-c', 'runpy.run_path(private)', '/opt/etc/bot/main.py'], 'runpy'),
        (['python3', '/opt/etc/bot/main.py'], 'direct'),
        (['python3', '-c', 'private'], 'unknown'),
        ([], 'unknown'),
    ):
        monkeypatch.setattr(sys, 'orig_argv', args, raising=False)
        data = router_metrics._service_python(None)
        assert data['launch'] == expected and data['age_seconds'] is None
        assert '/opt' not in str(data) and 'private' not in str(data)
