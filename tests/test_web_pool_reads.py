"""Pool views must remain readable while route/proxy application owns its lock."""
import ast
import copy
import hashlib
import json
from pathlib import Path
import sys
import threading
import time

import pytest

APP = Path(__file__).resolve().parents[1] / 'app'
sys.path.insert(0, str(APP))
import key_pool_store
import key_pool_web
import web_form_blocks
from proxy_apply_coordinator import ApplyCoordinator, install_proxy_controls


@pytest.fixture
def views(tmp_path):
    stored = {'vless': ['saved-key']}
    current = {'vless': 'active-key'}
    writes = []
    env = {
        '_load_current_keys': lambda: current,
        '_load_key_pools': lambda: stored,
        '_key_pool_store': lambda: key_pool_store,
        '_save_key_pools': lambda pools: writes.append(pools),
        '_key_pool_web': lambda: key_pool_web,
        'web_form_blocks': web_form_blocks,
        'POOL_PROTOCOL_ORDER': key_pool_store.PROTOCOLS,
        '_subscription_public_settings': lambda: {},
        '_telegram_icon_html': lambda **kw: '',
        '_youtube_icon_html': lambda **kw: '',
        '_get_pool_probe_progress': lambda: {},
        '_load_custom_checks': lambda: [],
        '_load_key_probe_cache': lambda: {},
        '_service_route_summary': lambda: {},
        '_default_web_protocol': lambda: 'vless',
        '_pool_probe_progress_label': lambda *args: '',
        '_light_pool_summary_with_cache_fallback': lambda *args: {'note': 'summary'},
        '_pool_proto_label': lambda proto: proto,
        '_pool_key_display_name': lambda key: key,
        '_hash_key': lambda key: hashlib.sha256(key.encode()).hexdigest(),
        '_web_pool_snapshot_worker_payload': lambda **kw: None,
        '_overlay_live_pool_status': lambda value: value,
        '_background_task_economy_mode': lambda: False,
        'background_task_skip_log_at': {},
        'BACKGROUND_TASK_SKIP_LOG_INTERVAL_SECONDS': 60,
        '_write_runtime_log': lambda message: None,
        '_pool_summary_cache_signature': lambda *args: ('test',),
        'pool_summary_cache_lock': threading.Lock(),
        'pool_summary_cache': {},
        '_pool_summary_with_persisted_fallback': lambda value: value,
        '_pool_summary_with_latest_run': lambda value: value,
        'json': json,
        'time': time,
    }
    names = {
        '_ensure_current_keys_in_pools', '_key_pools_read_snapshot',
        '_web_pool_form_context', '_web_protocol_panel_html',
        '_web_pools_payload', '_web_pools_light_payload', '_web_pool_snapshot',
        '_web_custom_checks_light', '_format_pool_summary',
        '_pool_status_summary', '_pool_summary_count',
    }
    tree = ast.parse((APP / 'bot.py').read_text(encoding='utf-8'))
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
    assert len(nodes) == len(names)
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(APP / 'bot.py'), 'exec'), env)
    control = ApplyCoordinator(tmp_path)
    install_proxy_controls(env, control, metadata=('_ensure_current_keys_in_pools',))
    return env, control, stored, current, writes


@pytest.mark.parametrize('view', ['form', 'panel', 'pools', 'light_pools', 'worker_pools',
                                  'snapshot', 'private_snapshot', 'summary', 'telegram'])
def test_views_complete_while_route_apply_is_busy(views, view):
    env, control, stored, current, writes = views
    original = copy.deepcopy(stored)
    if view == 'light_pools':
        env['_background_task_economy_mode'] = lambda: True
    if view == 'worker_pools':
        env['_web_pool_snapshot_worker_payload'] = lambda **kw: {'pools': {'vless': []}}
    calls = {
        'form': lambda: env['_web_pool_form_context'](current, {}, '', {'api_status': 'ok'}, False, {}),
        'panel': lambda: env['_web_protocol_panel_html']('vless', current, {}, ''),
        'pools': lambda: env['_web_pools_payload'](include_summary=True, include_custom_checks=True),
        'light_pools': lambda: env['_web_pools_payload'](include_summary=True, include_custom_checks=True),
        'worker_pools': lambda: env['_web_pools_payload'](),
        'snapshot': lambda: env['_web_pool_snapshot'](),
        'private_snapshot': lambda: env['_web_pool_snapshot'](include_keys=True),
        'summary': lambda: env['_pool_status_summary'](),
        'telegram': lambda: env['_format_pool_summary'](),
    }
    result, errors = [], []
    def read():
        try:
            result.append(calls[view]())
        except BaseException as error:
            errors.append(error)
    reader = threading.Thread(target=read)
    try:
        with control.mutation():
            reader.start()
            reader.join(2)
            assert not reader.is_alive(), 'A read waited for the route/proxy apply lock'
            assert not errors, errors
            assert result[0]
            assert not writes
            assert stored == original
    finally:
        reader.join(3)


@pytest.mark.parametrize('use_default', [True, False])
def test_read_snapshot_includes_active_key_without_persisting(views, use_default):
    env, _control, stored, current, writes = views
    snapshot = env['_key_pools_read_snapshot'](None if use_default else current)
    assert snapshot['vless'] == ['saved-key', 'active-key']
    snapshot['vless'].append('view-only')
    assert stored == {'vless': ['saved-key']}
    assert not writes
    assert env['_key_pools_read_snapshot']({})['vless'] == ['saved-key']


def test_write_sync_still_waits_for_apply_and_persists_active_key(views):
    env, control, _stored, _current, writes = views
    entered, finished = threading.Event(), threading.Event()
    def synchronize():
        entered.set()
        env['_ensure_current_keys_in_pools']()
        finished.set()
    writer = threading.Thread(target=synchronize)
    try:
        with control.mutation():
            writer.start()
            assert entered.wait(1)
            assert not finished.wait(.1)
            assert not writes
        assert finished.wait(2)
        assert writes[0]['vless'] == ['saved-key', 'active-key']
    finally:
        writer.join(3)


def test_lite_queries_never_share_incompatible_pool_summary():
    from web_get_actions import _status_payload
    for order in ((True, False), (False, True)):
        cache, calls = {}, []
        ctx = dict(pool_enabled=True, status_api_cache_ttl=10, time_provider=lambda: 10,
                   get_status_api_cache=cache.get, load_current_keys=lambda: {},
                   store_status_api_cache=lambda p, t, k: cache.update({k: dict(timestamp=t, payload=p)}),
                   cached_status_snapshot=lambda keys: {},
                   pool_status_summary=lambda keys: calls.append('full') or {'ok': True})
        for compact in order * 2:
            result = _status_payload(ctx, 'lite=1&compact=' + str(int(compact)))
            assert 'router_health' not in result
            assert result['pool_summary'] == (None if compact else {'ok': True})
        assert calls == ['full']

@pytest.mark.parametrize('clients', [1, 2, 4])
def test_status_reuses_work_per_variant_only(clients):
    from concurrent.futures import ThreadPoolExecutor
    from web_get_actions import _status_payload
    cache, calls, guarded = {}, [], []
    keys = ('lite', 'lite_full', 'compact', 'full')
    ctx = dict(pool_enabled=True, status_api_cache_ttl=10, time_provider=lambda: 20,
               get_web_command_state=lambda: calls.append('command') or {},
               status_build_locks={k: threading.Lock() for k in keys},
               get_status_api_cache=cache.get, load_current_keys=lambda: {},
               store_status_api_cache=lambda p, t, k: cache.update({k: dict(timestamp=t, payload=p)}),
               cached_status_snapshot=lambda keys: time.sleep(.02) or {},
               guard_status_payload=lambda p: guarded.append(1) or p,
               pool_status_summary=lambda keys: {'ok': True})
    with ThreadPoolExecutor(max_workers=clients) as pool:
        for query in ('lite=1&compact=1', 'lite=1', 'compact=1', ''):
            results = list(pool.map(lambda q: _status_payload(ctx, q), [query] * clients))
            assert all(('router_health' in p) == ('lite' not in query) for p in results)
            assert all(bool(p['pool_summary']) == ('compact' not in query) for p in results)
    assert len(calls) == len(cache) == 4
    assert len(guarded) == clients * 4
    ctx['get_pool_probe_progress'] = lambda: {'running': True, 'total': 2}
    assert _status_payload(ctx)['pool_probe_running']
    assert not cache['full']['payload']['pool_probe_running']


def test_status_invalidated_during_build_cannot_repopulate_cache():
    from web_get_actions import _status_payload
    tree = ast.parse((APP / 'bot.py').read_text(encoding='utf-8'))
    names = {'_get_web_status_api_cache', '_store_web_status_api_cache', '_invalidate_web_status_api_cache',
             '_reset_web_status_payloads'}
    env = dict(web_status_api_cache={}, web_status_api_cache_lock=threading.Lock(),
               _process_rss_kb=lambda: 0, time=time, _invalidate_pool_summary_cache=lambda: None)
    nodes = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in names]
    exec(compile(ast.Module(body=nodes, type_ignores=[]), str(APP / 'bot.py'), 'exec'), env)
    get = env['_get_web_status_api_cache']
    ctx = dict(pool_enabled=True, status_api_cache_ttl=10, get_status_api_cache=get,
               load_current_keys=lambda: {}, store_status_api_cache=env['_store_web_status_api_cache'],
               status_cache_revision=lambda: env['web_status_api_cache'].get('revision', False),
               cached_status_snapshot=lambda _: env['_invalidate_web_status_api_cache']() or {})
    assert _status_payload(ctx, 'compact=1')['status_pending']
    assert get('compact') is None
    ctx['cached_status_snapshot'] = lambda _: {'web': {'updated': True}}
    assert _status_payload(ctx, 'compact=1')['web']['updated']
    assert get('compact')['payload']['web']['updated']
    env['_invalidate_web_status_api_cache']()
    env.update(_process_rss_kb=lambda: 200, MEMORY_CLEANUP_RSS_KB=100)
    assert _status_payload(ctx, 'compact=1')['web']['updated']
    assert get('compact') is None
    ctx['guard_status_payload'] = lambda p: env['_invalidate_web_status_api_cache']() or p
    assert _status_payload(ctx, 'compact=1')['status_pending']


def test_ready_status_guard_runs_outside_lock_and_clears_request():
    from concurrent.futures import ThreadPoolExecutor
    from web_get_actions import _status_payload
    scope, ready = threading.local(), threading.Barrier(4)
    lock = threading.Lock()

    def guard(payload):
        assert not lock.locked() and scope.values == {}
        scope.values['id'] = threading.get_ident()
        ready.wait(timeout=3)
        return dict(payload, current=scope.values['id'])

    ctx = dict(status_request=scope, status_build_locks={'full': lock}, status_api_cache_ttl=10,
               guard_status_payload=guard, time_provider=lambda: 3,
               get_status_api_cache=lambda _: dict(timestamp=2, payload={'web': {}}))

    def request(_):
        result = _status_payload(ctx)
        assert not hasattr(scope, 'values')
        return result['current']

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert len(set(pool.map(request, range(4)))) == 4


def test_busy_status_no_duplicate_build_or_expired_result():
    from web_get_actions import _status_payload

    class Busy:
        def acquire(self, timeout):
            assert 0 < timeout <= 1
            return False

    ctx = dict(status_build_locks={'lite': Busy()}, status_api_cache_ttl=10,
               load_current_keys=lambda: pytest.fail('duplicate build'), time_provider=lambda: 30,
               get_status_api_cache=lambda _: dict(timestamp=1, payload={'old': True}))
    response = _status_payload(ctx, 'compact=1&lite=1')
    assert response['status_pending'] and 'old' not in response and 'router_health' not in response


def test_youtube_owner_read_only_and_idempotent_on_commit(tmp_path, monkeypatch):
    import youtube_route_owner as owner
    state = tmp_path / 'owner.json'
    events = []
    store = owner._store_last_owner
    monkeypatch.setattr(owner, '_store_last_owner', lambda path, key: events.append(key) or store(path, key))
    for key, file in owner.ROUTE_FILES:
        (tmp_path / file).write_text('\n'.join(owner.service_route_entries('youtube')) if key == 'vless2' else '')
    args = dict(unblock_dir=tmp_path, state_path=state)
    assert owner.resolve_youtube_route_owner(**args, persist=False)['protocol'] == 'vless2'
    assert not events and not state.exists()
    for _ in range(2):
        assert owner.resolve_youtube_route_owner(**args)['protocol'] == 'vless2'
    assert events == ['vless2']
