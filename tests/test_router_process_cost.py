"""Regression tests for CPU and memory pressure on low-storage routers."""
import ast
import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest

APP = Path(__file__).resolve().parents[1] / 'app'
sys.path.insert(0, str(APP))
import failover_services as services
import health_check_runner as health
import service_routes


def _probe(timeout=2, **kwargs):
    return services.probe_active_route(
        'test-proxy', {'telegram': True}, authenticated=True,
        timeouts=(1, 2), timeout=timeout, check_http=None, check_custom=None, **kwargs)


@pytest.mark.parametrize('ok', [True, False, None])
def test_probe_same_verdict_and_transport(monkeypatch, ok):
    calls = []
    monkeypatch.setattr(health, '_check_telegram', lambda data: (calls.append(data) or ok, ''))
    verdict, service, values = _probe()
    assert verdict is ok and values['tg_ok'] is ok
    assert service == ('' if ok else 'telegram')
    assert calls[0]['authenticated'] and calls[0]['proxy_url'] == 'test-proxy'


def test_one_stalled_check_does_not_block_future_probes(monkeypatch):
    gate, entered = threading.Event(), threading.Event()
    calls = []

    def stalled(*args, **kwargs):
        calls.append(1)
        entered.set()
        gate.wait(3)
        return False, 'expired', {}

    monkeypatch.setattr(services, 'check_required', stalled)
    try:
        assert _probe(0.05) is None
        assert entered.wait(1)
        assert _probe() is None and len(calls) == 1
    finally:
        gate.set()
    assert services._active_probe_lock.acquire(timeout=2)
    services._active_probe_lock.release()
    monkeypatch.setattr(services, 'check_required', lambda *a, **k: (True, '', {}))
    assert _probe() == (True, '', {})


def test_transport_error_is_not_a_route_failure(monkeypatch):
    def bad(*args, **kwargs):
        raise OSError()
    monkeypatch.setattr(services, 'check_required', bad)
    assert _probe() is None
    assert not services._active_probe_lock.locked()


@pytest.mark.parametrize('same_key,same_revision', [(True, True), (False, True), (True, False)])
def test_periodic_probe_vs_commit(monkeypatch, same_key, same_revision):
    source = ast.parse((APP / 'bot.py').read_text())
    node = next(n for n in source.body if getattr(n, 'name', '') == '_check_required_route')
    contract = {'revision': 'now', 'custom': []}
    workers, updates = [], []
    env = dict(
        proxy_settings={'vless': 'fake'}, _app_mode_telegram_enabled=lambda: True,
        _status_check_http=None, _check_custom_target_through_proxy=None,
        POOL_PROBE_HTTP_CONNECT_TIMEOUT=2, POOL_PROBE_HTTP_READ_TIMEOUT=3,
        POOL_FAILOVER_PROCESS_WORKER_TIMEOUT_SECONDS=60,
        _post_apply_current_matches=lambda p, k: same_key,
        _current_failover_service_contracts=lambda: {'vless': contract} if same_revision else {},
        _record_key_probe=lambda *a, **kw: updates.append(kw),
        _find_pool_failover_candidate_in_process=lambda *a, **kw: workers.append(kw) or True,
    )
    monkeypatch.setattr(services, 'probe_active_route', lambda *a, **kw: (True, '', {'tg_ok': True}))
    exec(compile(ast.Module(body=[node], type_ignores=[]), 'bot.py', 'exec'), env)
    check = env['_check_required_route']
    answer = check('vless', 'fake-key', contract, detailed=True)
    assert not workers
    if same_key and same_revision:
        assert answer == {'verdict': True, 'service': ''}
        assert len(updates) == 1 and updates[0]['verification_kind'] == 'runtime'
    else:
        assert not updates and answer is None
    assert check('vless', 'fake-key', contract, record=False) is True
    assert len(workers) == 1 and workers[0]['record_confirmation'] is False


def test_empty_ipsets_do_not_trigger_list_reads(monkeypatch):
    for name in ('_read_all_routes', '_service_item_id_set'):
        monkeypatch.setattr(service_routes, name, lambda *a: pytest.fail('unnecessary route scan'))
    assert not service_routes.cleanup_runtime_service_route_intersections(
        report={'issues': [{'kind': 'unrelated'}]})['pairs']


@pytest.mark.skipif(not shutil.which('sh') or sys.platform == 'win32', reason='requires POSIX sh')
def test_signature_fallback_and_changes(tmp_path):
    script = (APP / 'S99unblock').read_text()
    fn = script[script.index('route_content_signature()'):script.index('priority_refresh_signature()')]
    path = tmp_path / 'test list.txt'
    path.write_text('abc')
    before = path.stat()

    def signature(setup=':'):
        body = fn + '\n' + setup + '\nroute_content_signature "$1"'
        return subprocess.run(['sh', '-c', body, 'test', str(path)], text=True, capture_output=True)

    first = signature()
    assert first.returncode == 0 and len(first.stdout.strip()) == 64
    assert signature('stat() { return 1; }').stdout == first.stdout
    path.write_text('xyz')
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    second = signature()
    assert second.returncode == 0 and second.stdout != first.stdout
    for setup in ('PATH=/nonexistent', 'sha256sum() { return 1; }',
                  'sha256sum() { if [ "$#" = 0 ]; then echo abc; else command sha256sum "$@"; fi; }',
                  'sha256sum() { command sha256sum "$@"; [ "$#" != 0 ]; }'):
        failed = signature(setup)
        assert failed.returncode != 0 and not failed.stdout
    path.unlink()
    assert signature().returncode != 0


@pytest.mark.skipif(not shutil.which('sh') or sys.platform == 'win32', reason='requires POSIX sh')
def test_launch_preserves_entrypoint_and_import_path(tmp_path):
    # Exercise the exact shell command with no actual router services.
    service = (APP / 'S99telegram_bot').read_text()
    block = service[service.index("        launcher='"):service.index('        pid=$!')]
    package = tmp_path / 'test folder'
    package.mkdir()
    (tmp_path / 'local_config.py').write_text('raise AssertionError("wrong cwd")')
    (package / 'local_config.py').write_text('VALUE = 17')
    entry = package / 'main.py'
    entry.write_text(
        'import __main__, sys, os, local_config\n'
        'assert sys.argv == [__file__] and __name__ == "__main__"\n'
        'assert __main__.__dict__ is globals() and sys.dont_write_bytecode\n'
        'assert sys.path[0] == os.path.dirname(__file__)\n'
        'assert local_config.VALUE == 17 and sys.flags.optimize == 0\n'
        'if os.path.isfile("/proc/self/cmdline"):\n'
        '    assert os.fsencode(__file__) in open("/proc/self/cmdline","rb").read().split(b"\\0")\n'
        'print("entered")\n'
    )
    log = tmp_path / 'result'
    script = 'MAIN_SCRIPT="$1"\nLOG_FILE="$2"\n' + block + '\nwait "$!"'
    for shell in [['sh']] + ([['busybox', 'ash']] if shutil.which('busybox') else []):
        result = subprocess.run([*shell, '-c', script, 'test', str(entry), str(log)], cwd=tmp_path)
        assert result.returncode == 0, log.read_text()
    assert set(log.read_text().splitlines()) == {'entered'}
    assert not (package / '__pycache__').exists()
