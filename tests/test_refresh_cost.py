import hashlib
import json
from pathlib import Path
import sys

import pytest

APP = Path(__file__).resolve().parents[1] / 'app'
sys.path.insert(0, str(APP))
import key_pool_store as store
import probe_cache
import subscription_refresh_runtime as refresh
import subscription_runtime as subscriptions
import unblock_lists


@pytest.mark.parametrize('size', [0, 1, 4, 5, 32, 100, 184, 500, 2000])
def test_compact_cache_keeps_exact_bytes(tmp_path, size):
    path = tmp_path / 'sample'
    data = {str(i): {'label': 'пример "строки" 🌎', 'check': [True, None, i]} for i in range(size)}
    probe_cache._atomic_write_key_probe_cache(path, data)
    assert path.read_bytes() == json.dumps(data, ensure_ascii=False, separators=(',', ':')).encode()
    before = path.read_bytes()
    with pytest.raises(TypeError):
        probe_cache._atomic_write_key_probe_cache(path, dict(data, bad=object()))
    assert path.read_bytes() == before
    assert len(list(tmp_path.iterdir())) == 1


def test_label_cache_lifetime_and_ownership(monkeypatch):
    checked = []
    test = store.subscription_key_is_error_placeholder
    monkeypatch.setattr(store, 'subscription_key_is_error_placeholder',
                        lambda x: checked.append(x) or test(x))
    keys = ['tag#%D0%A2', 'tag#hwid%20required']
    with pytest.raises(ValueError):
        with store.subscription_label_cache():
            for _ in range(4):
                with store.subscription_label_cache():
                    assert store.remove_subscription_error_placeholders(keys) == (keys[:1], 1)
            raise ValueError
    assert checked == keys
    assert store.remove_subscription_error_placeholders(keys) == (keys[:1], 1)
    assert checked == keys * 2


@pytest.mark.parametrize('suffix', ['', store.RECOVERY_SUFFIX])
def test_unchanged_pool_does_not_skip_recovery(tmp_path, monkeypatch, suffix):
    location = str(tmp_path / 'keys')
    pools = store.save_key_pools(location, {'vless': ['one', 'two']})
    writes = []
    writer = store._atomic_write_key_pools
    monkeypatch.setattr(store, '_atomic_write_key_pools',
                        lambda name, data: writes.append(name) or writer(name, data))
    assert store.save_key_pools(location, pools, skip_identical=True) == pools
    assert not writes
    for corrupt in ['{', '{}', None]:
        path = Path(location + suffix)
        if corrupt is None:
            path.unlink()
        else:
            path.write_text(corrupt, encoding='utf8')
        store.save_key_pools(location, pools, skip_identical=True)
        assert json.loads(path.read_text()) == pools
        assert writes.pop() == location


def test_persist_intent_even_if_pool_was_updated_before_source():
    source = dict(url='https://example.invalid/a', hwid_enabled=True,
                  imported_keys=['old'], managed_keys=['old'])
    updates = []
    keys = ['old', 'added']
    assert refresh.refresh_subscription_once(
        'vless', source, auto_refresh_allowed=lambda p: True,
        fetch_keys=lambda *a, **kw: ({'vless': keys}, ''),
        add_keys_to_pool=lambda *a, **kw: ({}, [], [], keys, []),
        update_record=lambda p, **kw: updates.append(kw),
        write_log=lambda msg: None, track_probes=True,
    )
    state = subscriptions.update_subscription_record({}, 'vless', **updates[0])
    saved = subscriptions.serialize_subscription_state(state, normalized=True)
    recovered = subscriptions.normalize_subscription_state(json.loads(json.dumps(saved)))
    assert recovered == state
    assert state['vless']['sources'][0]['pending_probe_ids'] == [hashlib.sha1(b'added').hexdigest()]
    done = subscriptions.update_subscription_record(
        recovered, 'vless', url=source['url'], pending_probe_ids=[])
    assert 'pending_probe_ids' not in done['vless']['sources'][0]
    assert done['vless']['managed_keys'] == keys


def test_probe_handoff_rechecks_source_and_membership(monkeypatch):
    import ast
    import os
    import threading
    import time
    source = (APP / 'bot.py').read_text(encoding='utf-8')
    tree = ast.parse(source)
    tree.body = [n for n in tree.body if getattr(n, 'name', '') == '_dispatch_subscription_probe']
    events = []
    hash_key = lambda k: hashlib.sha1(k.encode()).hexdigest()
    record = dict(url='https://example.invalid/a', id='a', last_success_at=time.time(),
                  managed_keys=['gone', 'active', 'old'], pending_probe_ids=list(map(hash_key, ['gone', 'active'])))
    ctx = dict(subscription_operation_lock=threading.Lock(), pool_probe_lock=threading.Lock(),
               _update_maintenance_active=lambda: False, time=time, os=os, _hash_key=hash_key,
               _key_pool_store=lambda: store,
               _subscription_record=lambda *a, **kw: record,
               _load_key_pools=lambda: {'vless': ['old', 'active']},
               _probe_pool_keys_background=lambda p, keys: events.append(keys) or (False, 1),
               _update_subscription_record=lambda p, **kw: events.append(kw['pending_probe_ids']))
    exec(compile(tree, 'bot.py', 'exec'), ctx)
    dispatch = ctx['_dispatch_subscription_probe']
    with ctx['pool_probe_lock']:
        dispatch('vless', record)
    assert not events
    with monkeypatch.context() as mp:
        mp.setattr(os.path, 'isdir', lambda path: True)
        dispatch('vless', record)
        assert not events
        record['last_success_at'] -= 100
        dispatch('vless', record)
    assert events == [['active']]
    ctx['_probe_pool_keys_background'] = lambda p, keys: events.append(keys) or (True, 1)
    dispatch('vless', record)
    assert events == [['active'], ['active'], []]
    ctx['_subscription_record'] = lambda *a, **kw: {}
    dispatch('vless', record)
    assert len(events) == 3


@pytest.mark.parametrize('rc', [0, 1, 3, 4])
def test_partial_refresh_is_not_a_complete_apply(rc, monkeypatch):
    from types import SimpleNamespace
    monkeypatch.setattr(unblock_lists.subprocess, 'run', lambda *a, **kw: SimpleNamespace(returncode=rc))
    if not rc:
        unblock_lists.run_list_refresh('test')
    else:
        with pytest.raises(RuntimeError, match={3: 'частично', 4: 'уже выполняется'}.get(rc, 'не удалось')):
            unblock_lists.run_list_refresh('test')


@pytest.mark.parametrize('fail', [False, True])
@pytest.mark.parametrize('edit', [False, True])
def test_source_changed_during_fetch_cannot_be_resurrected(fail, edit):
    record = dict(id='a', url='https://example.invalid/source', hwid_enabled=True)
    latest = record.copy()

    def fetch(*args, **kwargs):
        if edit:
            latest.update(hwid_enabled=False)
        else:
            latest.clear()
        if fail:
            raise TimeoutError()
        return {'vless': ['new']}, ''

    def forbidden(*args, **kwargs):
        pytest.fail('a stale fetch must not update the pool or recreate its source')

    assert not refresh.refresh_subscription_once(
        'vless', record, auto_refresh_allowed=lambda proto: True, fetch_keys=fetch,
        add_keys_to_pool=forbidden, update_record=forbidden, write_log=lambda msg: None,
        current_source=lambda: latest, track_probes=True,
    )
