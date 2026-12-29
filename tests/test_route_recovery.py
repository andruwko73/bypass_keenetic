"""Service ownership, shared recovery holds and user-visible commit history."""
import json
import sys
import threading
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
import event_history
import failover_services as policy
import failover_candidate_runner as worker
import key_pool_store
import pool_probe_runner
from protocol_catalog import PROTOCOL_DISPLAY_ORDER as PROTOCOLS
from test_failover_services import bot_function


@pytest.mark.parametrize('proto', PROTOCOLS)
@pytest.mark.parametrize('telegram_here', [False, True])
def test_entire_candidate_pipeline_only_checks_assigned_services(proto, telegram_here, monkeypatch):
    import telegram_healthcheck
    monkeypatch.setattr(telegram_healthcheck, 'check_telegram_service_through_proxy',
                        lambda *a, **kw: pytest.fail('implicit primary Telegram check'))
    check = {'id': 'chatgpt_services', 'url': 'https://chat.example.invalid'}
    contract = policy.build_contracts([check], {proto: ['chat.example.invalid']},
                                     telegram_proto=proto if telegram_here else '')[proto]
    assert contract['telegram'] is telegram_here
    calls = []; records = []; stopped = []
    def telegram(*a, **kw):
        assert telegram_here
        calls.append('telegram')
        return True, ''
    def custom(*a, **kw):
        calls.append('chatgpt')
        return True, ''
    cache = {'first': {'tg_ok': False, 'ts': 99}, 'second': {'tg_ok': True, 'ts': 100}}
    candidates = key_pool_store.failover_candidates(
        {proto: ['old', 'first', 'second']}, proto, 'old', protocols=(proto,),
        service='route', key_probe_cache=cache, hash_key=str, skip_failed=True,
        recent_failure_backoff_seconds=300, now=110)
    assert candidates == [(proto, 'first'), (proto, 'second')]
    result = pool_probe_runner.find_pool_failover_candidate(
        candidates, service='route', service_contracts={proto: contract}, check_custom=custom,
        batch_size=1, test_port='12000', proxy_outbound_from_key=lambda *a: {},
        wait_for_socks5=lambda *a, **kw: True, check_telegram_api=telegram,
        check_http=lambda *a, **kw: pytest.fail('unassigned YouTube'),
        record_key_probe=lambda *a, **kw: records.append(kw), proto_label=str,
        log=lambda *a: None, telegram_timeouts=(1, 1), http_timeouts=(1, 1),
        validate_outbound=lambda *a: None, build_config_batch=lambda *a: {},
        start_xray=lambda *a: ('process', 'config'), stop_xray=lambda *a: stopped.append(a),
        cleanup_runtime=lambda **kw: None)
    assert result[:2] == (proto, 'first') and stopped
    assert calls == (['telegram', 'chatgpt'] if telegram_here else ['chatgpt'])
    assert records[-1]['custom'] == {'chatgpt_services': True}
    assert all('tg_ok' not in r for r in records) if not telegram_here else records[-1]['tg_ok']


@pytest.mark.parametrize('proto', PROTOCOLS)
def test_active_confirmation_worker_preserves_failure_identity_without_telegram(proto, tmp_path, monkeypatch):
    monkeypatch.setattr(worker, '_telegram_check', lambda *a: lambda *a, **kw: pytest.fail('Telegram'))
    monkeypatch.setattr(worker, '_check_custom', lambda *a, **kw: (False, 'HTTP 451'))
    monkeypatch.setattr(worker, 'record_key_probe', lambda *a, **kw: None)
    monkeypatch.setattr(worker, 'find_pool_failover_candidate', lambda *a, **kw: pytest.fail('new Xray'))
    source, result = tmp_path/'input', tmp_path/'result'
    source.write_text(json.dumps({'service': 'route', 'confirmation_proxy': 'fixture',
        'confirmation_verdict': True, 'candidates': [[proto, 'old']],
        'service_contracts': {proto: {'telegram': False, 'youtube': False, 'custom': [
            {'id': 'chatgpt_services', 'url': 'https://chat.example.invalid'}]}}}))
    assert worker.run_failover_candidate_worker(source, result) == 2
    report = json.loads(result.read_text())
    assert report['confirmation_verdict'] is False
    assert report['confirmation_service'] == 'chatgpt_services'


def run_sequence(sequence, *, identities=None, valid=True):
    state = {}; applied = []
    for i, evidence in enumerate(sequence):
        policy.required_route_recovery(state, (identities or ['old']*len(sequence))[i],
            now=100+i*60, check_active=lambda: evidence, select_candidate=lambda: 'new',
            still_valid=lambda c: valid, apply_candidate=applied.append)
    return state, applied


@pytest.mark.parametrize('interrupt', [True, None, {'verdict': False, 'service': 'discord'}])
def test_unrelated_failure_success_and_unknown_interrupt_confirmation(interrupt):
    failed = {'verdict': False, 'service': 'chatgpt_services'}
    _, applied = run_sequence([failed, failed, interrupt, failed, failed])
    assert applied == []
    _, applied = run_sequence([failed, failed, interrupt, failed, failed, failed])
    assert applied == ['new']


def test_key_change_does_not_erase_cooldown_and_stale_results_never_apply():
    failed = {'verdict': False, 'service': 'chatgpt_services'}
    state, applied = run_sequence([failed]*6, identities=['old']*3+['new']*3)
    assert applied == ['new'] and state['retry_at'] == 520
    assert run_sequence([failed]*3, valid=False)[1] == []


@pytest.mark.parametrize('proto', PROTOCOLS)
def test_reservation_is_atomic_and_commit_extends_shared_hold(proto):
    gate = policy.RouteRecoveryGate()
    barrier = threading.Barrier(3); results=[]
    def reserve():
        barrier.wait(); results.append(gate.deferred(proto, 100, reserve=True))
    threads=[threading.Thread(target=reserve) for _ in range(2)]
    for t in threads:t.start()
    barrier.wait()
    for t in threads:t.join()
    assert sorted(results) == [False, True]
    gate.committed(proto, 145)
    assert gate.deferred(proto, 444) and not gate.deferred(proto, 445)
    other=next(p for p in PROTOCOLS if p != proto)
    assert not gate.deferred(other, 150)
    gate.reject(proto, 'old', 100)
    assert not gate.eligible(proto, 'old', 699)
    assert gate.eligible(proto, 'old', 700)
    assert gate.eligible(proto, 'different', 150)


@pytest.mark.parametrize('name,args', [
    ('_attempt_auto_failover', ()),
    ('_attempt_chatgpt_route_failover', ()),
    ('_switch_youtube_to_verified_candidate', ('vless', 'old', {}, {})),
])
def test_all_production_automations_obey_same_route_hold(name, args):
    gate=policy.RouteRecoveryGate(); gate.committed('vless', 100)
    env={'time':SimpleNamespace(time=lambda:150), '_route_recovery_gate':gate,
        '_key_apply_maintenance_active':lambda:False, '_telegram_route_protocol':lambda:'vless',
        '_app_mode_pool_enabled':lambda:True, '_update_maintenance_active':lambda:False,
        '_post_apply_ready':lambda:True, 'pool_apply_lock':threading.RLock(),
        '_current_failover_service_contracts':lambda:{'vless':{'custom':[{'id':'chatgpt_services'}]}},
        '_load_current_keys':lambda:{'vless':'old'}, '_chatgpt_failover_cursor':0,
        '_chatgpt_failover_states':{}, 'proxy_settings':{'vless':'fixture'}}
    call=bot_function(name, env)
    kwargs={'trigger':'failed','reason':'fixture'} if args else {}
    assert call(*args, **kwargs) is False


def test_five_commits_and_hundreds_of_checks_keep_exactly_five_history_rows(tmp_path):
    path=str(tmp_path/'history')
    for index in range(5):
        event_history.record_event(action='key_switch_auto', key_hash=str(index), event_path=path)
        for _ in range(150):
            event_history.record_event(action='failover_service_check', event_path=path)
            event_history.record_event(action='key_switch', source='youtube_failover_restore', event_path=path)
    rows=event_history.load_events(120,event_path=path)
    assert len(rows)==5 and {e['key_hash'] for e in rows}==set(map(str,range(5)))
    assert len(Path(path).read_text().splitlines())==5


def test_legacy_noise_is_filtered_before_limit_and_other_actions_survive(tmp_path):
    path=tmp_path/'history'
    rows=[{'ts':i,'action':'key_switch_auto','key_hash':str(i)} for i in range(5)]
    rows += [{'action':'web_command_finish'}, {'action':'key_switch'}, {'action':'scheduler_error','level':'error'}]
    rows += [{'action':'failover_service_check'}]*200
    path.write_text('\n'.join(json.dumps(e) for e in rows)+'\n')
    visible=event_history.load_events(120,event_path=str(path))
    assert len(visible)==8 and sum(e['action']=='key_switch_auto' for e in visible)==5
    event_history._trim_history(str(path),120,force=True)
    assert len(path.read_text().splitlines())==8


def test_diagnostic_log_is_deduplicated_bounded_and_never_writes_history():
    logs=[]
    env={'_failover_log_times':{},'time':SimpleNamespace(time=lambda:1000),
         '_write_runtime_log':logs.append, '_record_event':lambda *a,**kw:pytest.fail('history')}
    log=bot_function('_failover_service_log',env)
    for _ in range(100):log('same','route','vless')
    assert len(logs)==1
    for i in range(200):log(str(i),'route','vless')
    assert len(env['_failover_log_times'])<=128


def test_production_hot_filter_excludes_recently_rejected_key_and_then_rechecks():
    gate=policy.RouteRecoveryGate(); gate.reject('vmess','old',100)
    clock=[150]
    env={'_route_recovery_gate':gate,'time':SimpleNamespace(time=lambda:clock[0]),
         '_hash_key':str,'_logical_proxy_config':lambda *a:{},
         'proxy_live_backend':SimpleNamespace(apply_requirement=lambda *a,**kw:object())}
    select=bot_function('_automatic_hot_candidates',env)
    assert select([('vmess','old'),('vmess','new')])==[('vmess','new')]
    clock[0]=701
    assert select([('vmess','old')])==[('vmess','old')]


def test_manual_choice_discards_old_series_and_holds_automatic_recovery():
    gate=policy.RouteRecoveryGate()
    env={'_chatgpt_failover_states':{'vmess':{'failures':2}},'_route_recovery_gate':gate,
         'time':SimpleNamespace(time=lambda:100),'_hash_key':str,
         '_telegram_route_protocol':lambda:'vless','_youtube_route_protocol':lambda:'vless2'}
    reset=bot_function('_reset_failover_state_after_manual_apply',env)
    reset('vmess','manual')
    assert env['_chatgpt_failover_states']=={}
    assert gate.deferred('vmess',399) and not gate.deferred('vmess',400)


def test_six_assigned_routes_finish_confirmation_without_starvation():
    clock=[100]; applied=[]; checked=[]
    current={p:p+'-old' for p in PROTOCOLS}
    contracts=policy.build_contracts([{'id':'chatgpt_services','url':'https://chat.example.invalid'}],
                                    {p:['chat.example.invalid'] for p in PROTOCOLS})
    def check(proto,key,contract,**kw):
        checked.append((proto,clock[0]))
        return {'verdict':not key.endswith('-old'),'service':'chatgpt_services'}
    def install(proto,key,**kw):
        current[proto]=key; applied.append(proto)
    env={'time':SimpleNamespace(time=lambda:clock[0]),'_chatgpt_failover_cursor':0,
         '_chatgpt_failover_states':{},'_chatgpt_failover_guard':threading.local(),
         '_app_mode_pool_enabled':lambda:True,'_update_maintenance_active':lambda:False,
         '_key_apply_maintenance_active':lambda:False,'_post_apply_ready':lambda:True,
         'pool_apply_lock':threading.RLock(),'_current_failover_service_contracts':lambda:contracts,
         '_load_current_keys':lambda:dict(current),'_hash_key':str,'proxy_settings':dict(current),
         '_check_required_route':check,'_post_apply_current_matches':lambda p,k:current[p]==k,
         '_failover_candidate_still_valid':lambda *a:True,
         '_key_pool_store':lambda:SimpleNamespace(failover_candidates=lambda pools,p,key,**kw:[(p,p+'-new')]),
         '_load_key_pools':lambda:{},'_load_key_probe_cache':lambda:{},
         '_automatic_hot_candidates':lambda c:c,'_find_pool_failover_candidate':lambda c,**kw:(*c[0],None,None),
         'YOUTUBE_STREAM_GUARD_PROTOCOLS':PROTOCOLS,'YOUTUBE_STREAM_GUARD_FAILOVER_HOLD_SECONDS':60,
         '_youtube_stream_guard_active':lambda *a,**kw:False,'_install_key_for_protocol':install,
         '_audit_key_switch':lambda *a,**kw:None,'_invalidate_web_status_cache':lambda:None,
         '_invalidate_key_status_cache':lambda:None,'_write_runtime_log':lambda *a:None}
    run=bot_function('_attempt_chatgpt_route_failover',env)
    for i in range(18):
        clock[0]=100+i*60;run()
    assert set(applied)==set(PROTOCOLS) and len(applied)==6
    for proto in PROTOCOLS:
        times=[t for p,t in checked if p==proto]
        assert len(times)==3 and times[-1]-times[0]<=300


def test_route_assignments_for_every_combination():
    import itertools
    check = {'id': 'chatgpt_services', 'url': 'https://chat.example.invalid'}
    for tg, yt, chat in itertools.product(PROTOCOLS, repeat=3):
        contracts = policy.build_contracts([check], {chat: ['chat.example.invalid']},
                                           telegram_proto=tg, youtube_proto=yt)
        for proto in PROTOCOLS:
            assert contracts[proto]['telegram'] == (proto == tg)
            assert contracts[proto]['youtube'] == (proto == yt)
            assert bool(contracts[proto]['custom']) == (proto == chat)


def test_fresh_route_success_precedes_unknown_and_stale_success():
    check = {'id': 'chatgpt_services', 'url': 'https://chat.example.invalid'}
    contract = policy.build_contracts([check], {'vless2': ['chat.example.invalid']},
                                      youtube_proto='vless2')['vless2']
    good = dict(yt_ok=True, yt_checked_ts=9000, ts=9000, custom={'chatgpt_services': True},
                custom_times={'chatgpt_services': 9000},
                custom_signatures={'chatgpt_services': policy.check_signature(contract['custom'][0])})
    assert policy.candidate_priority(good, contract, 9010) == 0
    assert policy.candidate_priority(dict(good, custom_signatures={}), contract, 9010) == 1
    assert policy.candidate_priority(good, contract, 15000) == 1
    assert policy.candidate_priority(dict(good, yt_ok=False), contract, 9010) == 2


def test_no_candidate_is_not_a_commit():
    gate = policy.RouteRecoveryGate()
    assert not gate.deferred('vless', 100, reserve=True)
    gate.release('vless', 120)
    assert gate.deferred('vless', 121) and not gate.deferred('vless', 151)
    gate.committed('vless', 160)
    gate.release('vless', 161)
    assert gate.deferred('vless', 450)


@pytest.mark.parametrize('service', ('telegram', 'youtube', 'route'))
@pytest.mark.parametrize('case', ('confirmed', 'recovered', 'unknown', 'candidate_failed', 'other_failure'))
def test_explicit_recovery_only_for_current_verified_failure(service, case):
    from proxy_apply_result import AutomaticApplyBlocked
    calls = []
    contract = {'custom': [{'id': 'chatgpt_services'}], 'youtube': True, 'telegram': True}
    failure = 'chatgpt_services' if service == 'route' else service
    def evidence(proto, key, *a, **kw):
        if key == 'new':
            return True
        return {'verdict': {'unknown': None, 'recovered': True}.get(case, False),
                'service': 'unrelated' if case == 'other_failure' else failure}
    def apply(proto, key, **kw):
        assert proto == 'vless2' and key == 'new' and kw['verify']()
        calls.append(proto)
    env = dict(proxy_live_backend=SimpleNamespace(require_confirmed=lambda *a: None, apply_cold_manual=apply),
               _post_apply_current_matches=lambda p, k: k == 'old',
               proxy_apply_control=SimpleNamespace(active_ticket=lambda: 12, require_current=lambda ticket: None),
               _logical_proxy_config=lambda *a: {}, _failover_candidate_still_valid=lambda *a: True,
               _failover_service_contracts={(service, 'vless2'): contract},
               _load_current_keys=lambda: {'vless2': 'old'}, _hash_key=str, time=SimpleNamespace(time=lambda: 10),
               _route_recovery_gate=policy.RouteRecoveryGate(), _check_required_route=evidence,
               _live_key_precheck=lambda *a: case != 'candidate_failed',
               _update_maintenance_active=lambda: False, _write_runtime_log=lambda *a: None,
               _restart_cold_key_runtime=lambda *a: True)
    run = bot_function('_restart_for_verified_recovery', env)
    if case == 'confirmed':
        run('vless2', 'new', (service, 'old'))
        assert calls == ['vless2']
    else:
        with pytest.raises(AutomaticApplyBlocked):
            run('vless2', 'new', (service, 'old'))
        assert not calls


def test_recovery_status_does_not_probe_or_expose_internal_data():
    import time
    state = dict(route='vless2', consecutive_failures=2, last_fail=time.time(),
                 last_failure_message='private diagnostic', empty_attempt=True, last_attempt=time.time())
    backend = SimpleNamespace(hot_enabled=True)
    describe = bot_function('_route_recovery_status', dict(
        time=time, auto_failover_state=state, youtube_failover_states={},
        _chatgpt_failover_states={}, proxy_live_backend=backend))
    text = describe()
    assert 'горячая' in text and 'VLESS 2' in text and 'повтор' in text and 'private' not in text
    backend.hot_enabled = False
    assert 'с перезапуском' in describe()


@pytest.mark.parametrize('service,field,other', [('telegram', 'tg', 'yt'), ('youtube', 'yt', 'tg')])
@pytest.mark.parametrize('ok', [True, False])
def test_ranking_uses_only_checked_service(service, field, other, ok):
    import probe_cache
    cache = {}
    def update(stamp, **kw):
        assert probe_cache.update_key_probe_cache_entry(
            cache, 'vless', 'fixture', key_id='sample', now=stamp,
            allow_recent_success_downgrade=True, **kw)
    contract = {service: True}
    update(1000, **{field + '_ok': ok})
    update(4599, **{other + '_ok': True})
    assert policy.candidate_priority(cache['sample'], contract, 4599) == (0 if ok else 2)
    assert policy.candidate_priority(cache['sample'], contract, 4600) == 1
    update(6000, custom={'example': True})
    assert policy.candidate_priority(cache['sample'], contract, 6000) == 1
    assert policy.candidate_priority(cache['sample'], contract, 999) == 1
    old = {field + '_ok': ok, 'ts': 999}
    assert policy.candidate_priority(old, contract, 1000) == (0 if ok else 2)
    old[other + '_checked_ts'] = 999
    assert policy.candidate_priority(old, contract, 1000) == 1
    old[field + '_ts'] = 998
    assert policy.candidate_priority(old, contract, 1000) == (0 if ok else 2)


def test_expired_telegram_reserve_is_only_for_live_emergency_recheck():
    keys = ['current', 'reserve', 'other-active', 'failed']
    def get(now, emergency=True):
        return key_pool_store.failover_candidates(
            {'vless': keys}, 'vless', 'current', protocols=('vless',), hash_key=str,
            key_probe_cache={'reserve': {'tg_ok': False, 'tg_checked_ts': 100, 'ts': 999},
                             'failed': {'tg_ok': False, 'tg_checked_ts': 998, 'ts': 998}},
            now=now, recent_failure_backoff_seconds=900, skip_failed=True,
            retry_expired=emergency, exclude_keys={'other-active'})
    assert not get(999)
    assert not get(1000, False)
    assert get(1000) == [('vless', 'reserve')]
    keys.append('unverified')
    assert get(1000) == [('vless', 'unverified')]


def test_ranked_batches_rotate_and_reuse_active_snapshot():
    calls = []
    selections = []
    active = {name: 'current-' + name for name in PROTOCOLS}
    env = dict(time=SimpleNamespace(time=lambda: 4600), _hash_key=str,
               _current_failover_service_contracts=lambda: {'vless': {'revision': 'test', 'telegram': True}},
               _failover_service_contracts={}, _failover_candidate_cursor={},
               _load_current_keys=lambda: calls.append(1) or active,
               _load_key_probe_cache=lambda: {}, POOL_FAILOVER_PROCESS_WORKER_ENABLED=False,
               _find_pool_failover_candidate_inline=lambda batch, **kw: selections.append(batch))
    select = bot_function('_find_pool_failover_candidate', env)
    candidates = [('vless', str(x)) for x in range(13)]
    select(candidates)
    select(candidates)
    assert len(calls) == 2
    assert all(len(batch) == policy.MAX_CANDIDATES for batch in selections)
    assert set().union(*map(set, selections)) == set(candidates)
    snapshots = []
    env.update(_logical_proxy_config=lambda s: snapshots.append(dict(s)) or s,
               _route_recovery_gate=policy.RouteRecoveryGate(),
               proxy_live_backend=SimpleNamespace(apply_requirement=lambda *a, **kw: object()))
    hot = bot_function('_automatic_hot_candidates', env)
    assert hot(candidates[:8], allow_restart=False) == candidates[:8]
    assert len(calls) == 3
    assert snapshots[0] == active
    for snap, (_, key) in zip(snapshots[1:], candidates):
        assert snap == dict(active, vless=key)
