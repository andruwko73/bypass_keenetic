from copy import deepcopy
from pathlib import Path
import subprocess
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
from xray_live_apply import (
    HysteriaCacheGuard, LiveApplyError, XrayApi, balancer_tag, managed_config, switch_prepared_outbound,
)


def test_hysteria_cache_history_tracks_failed_trials_and_resets_only_on_new_core(tmp_path):
    guard = HysteriaCacheGuard(tmp_path / 'cache.json', limit=2)
    first = {'protocol': 'hysteria', 'tag': 'proxy-hysteria2',
             'settings': {'address': 'example.invalid', 'port': 443},
             'streamSettings': {'hysteriaSettings': {'auth': 'synthetic-old'}}}
    guard.initialize({'outbounds': [first]}, 'process-A')
    assert guard.check(first, 'process-A')
    changed = deepcopy(first)
    changed['streamSettings']['hysteriaSettings']['auth'] = 'synthetic-new'
    assert not guard.check(changed, 'process-A')
    trial = deepcopy(changed)
    trial['settings']['port'] = 8443
    assert guard.check(trial, 'process-A', reserve=True)
    # Even a failed candidate can have created a cache entry. Its changed
    # credentials must remain blocked after reconstructing the executor.
    guard = HysteriaCacheGuard(guard.path, limit=2)
    collision = deepcopy(trial)
    collision['streamSettings']['hysteriaSettings']['auth'] = 'third-synthetic-auth'
    assert not guard.check(collision, 'process-A')
    trial['settings']['port'] = 9443
    with pytest.raises(LiveApplyError, match='budget'):
        guard.check(trial, 'process-A')
    with pytest.raises(LiveApplyError, match='history'):
        guard.check(first, 'process-B')
    assert 'synthetic' not in guard.path.read_text() and 'example.invalid' not in guard.path.read_text()
    guard.initialize({'outbounds': [changed]}, 'process-B')
    assert guard.check(changed, 'process-B')
    guard.path.unlink()
    with pytest.raises(LiveApplyError, match='history'):
        guard.check(changed, 'process-B')


def test_hysteria_ipv6_spellings_cannot_bypass_auth_collision(tmp_path):
    guard = HysteriaCacheGuard(tmp_path / 'cache.json')
    first = {'protocol': 'hysteria', 'settings': {'address': '::1', 'port': 443},
             'streamSettings': {'hysteriaSettings': {'auth': 'synthetic-old'}}}
    guard.initialize({'outbounds': [first]}, 'process-A')
    changed = deepcopy(first)
    changed['settings']['address'] = '0:0:0:0:0:0:0:1'
    changed['streamSettings']['hysteriaSettings']['auth'] = 'synthetic-new'
    assert not guard.check(changed, 'process-A')


@pytest.fixture
def config():
    return {'inbounds': [{'tag': 'in-vless', 'protocol': 'socks', 'port': 10811}],
            'outbounds': [{'tag': 'proxy-vless', 'protocol': 'vless'},
                          {'tag': 'proxy-vless2', 'protocol': 'vless'},
                          {'tag': 'direct', 'protocol': 'freedom'}],
            'routing': {'domainStrategy': 'AsIs', 'rules': [
                {'type': 'field', 'inboundTag': ['in-vless'], 'outboundTag': 'proxy-vless'},
                {'type': 'field', 'domain': ['full:example.invalid'], 'outboundTag': 'proxy-vless2'},
            ]}}


def test_fixed_selectors_do_not_select_vless2_or_unverified_generation(config):
    original = deepcopy(config)
    value = managed_config(config, api_port=10899)
    assert config == original
    assert value['inbounds'][-1]['listen'] == '127.0.0.1'
    assert value['outbounds'][0]['protocol'] == 'blackhole'
    first, second = value['routing']['balancers']
    assert not second['selector'][0].startswith(first['selector'][0])
    assert not 'proxy-vless@g1.'.startswith(first['selector'][0])
    assert value['routing']['rules'][-1]['balancerTag'] == balancer_tag('proxy-vless')
    assert value['routing']['domainStrategy'] == 'AsIs'


@pytest.mark.parametrize('mutate', [
    lambda c: c.update(api={}),
    lambda c: c['routing'].update(balancers=[{'tag': 'foreign'}]),
    lambda c: c['outbounds'][0].update(proxySettings={'tag': 'proxy-vless2'}),
    lambda c: c['inbounds'][0].update(port='10899'),
    lambda c: c['outbounds'][0].update(tag='bypass-foreign'),
])
def test_config_migration_refuses_unsupported_topology(config, mutate):
    mutate(config)
    with pytest.raises(ValueError):
        managed_config(config, api_port=10899)


class FakeApi:
    def __init__(self, fault=None):
        self.handlers = {'proxy-vless@initial.': {}, 'independent': {}}
        self.selected = ''
        self.fault = fault
        self.calls = []

    def outbounds(self):
        return dict(self.handlers)

    def target(self, _):
        return self.selected

    def add(self, candidate):
        self.handlers[candidate['tag']] = candidate
        self.calls.append('add')
        if self.fault == 'add_response_lost':
            raise LiveApplyError('synthetic')

    def select(self, _, target):
        self.selected = target
        self.calls.append('select')
        if self.fault == 'select_response_lost':
            self.fault = None
            raise LiveApplyError('synthetic')

    def remove(self, tag):
        self.calls.append('remove')
        self.handlers.pop(tag, None)


def execute(api, *, verify=lambda: True, persist=lambda _: None, check=lambda: None,
            identity=lambda: 'boot:pid:start', checkpoint=lambda *_: None):
    return switch_prepared_outbound(
        api, logical_tag='proxy-vless', old_target='proxy-vless@initial.',
        candidate={'protocol': 'vless'}, generation=1, checkpoint=checkpoint,
        require_current=check, verify=verify, persist=persist,
        current_identity=identity, expected_identity='boot:pid:start',
    )


def test_success_keeps_old_handler_for_drain():
    api, checkpoints, saved = FakeApi(), [], []
    assert execute(api, checkpoint=lambda *v: checkpoints.append(v[0]), persist=saved.append) == 'proxy-vless@g1.'
    assert saved == ['proxy-vless@g1.']
    assert api.selected == 'proxy-vless@g1.'
    assert 'proxy-vless@initial.' in api.handlers
    assert 'independent' in api.handlers
    assert checkpoints == ['prepared', 'added', 'selected', 'verified']


@pytest.mark.parametrize('fault', ['add_response_lost', 'select_response_lost', 'health', 'disk'])
def test_failure_recovers_actual_state_without_restart(fault):
    api = FakeApi(fault)
    def persist(_):
        if fault == 'disk':
            raise OSError('synthetic')
    with pytest.raises(LiveApplyError, match='previous route restored'):
        execute(api, verify=lambda: fault != 'health', persist=persist)
    assert api.selected == ''
    assert set(api.handlers) == {'proxy-vless@initial.', 'independent'}
    assert 'restart' not in api.calls


def test_new_manual_intent_after_selection_rolls_back_before_persist():
    api, saved = FakeApi(), []
    def check():
        if api.selected:
            raise RuntimeError('superseded')
    with pytest.raises(LiveApplyError, match='previous route restored'):
        execute(api, check=check, persist=saved.append)
    assert saved == []
    assert api.selected == ''


def test_changed_process_during_verification_requires_recovery():
    api, identity, phases = FakeApi(), ['boot:pid:start'], []
    def verify():
        identity[0] = 'boot:pid:newstart'
        return True
    with pytest.raises(LiveApplyError, match='explicit recovery'):
        execute(api, identity=lambda: identity[0], verify=verify,
                checkpoint=lambda *v: phases.append(v[0]))
    assert phases[-1] == 'recovery_required'
    assert 'remove' not in api.calls


def test_api_failure_never_exposes_config_or_output(tmp_path):
    secret = 'synthetic-private-value'
    def fail(argv, **kwargs):
        assert all(secret not in value for value in argv)
        return subprocess.CompletedProcess(argv, 1, stdout=secret.encode(), stderr=secret.encode())
    api = XrayApi('xray', port=10899, directory=tmp_path, run=fail)
    with pytest.raises(LiveApplyError) as error:
        api.add({'protocol': 'vless', 'settings': {'secret': secret}})
    assert secret not in str(error.value)
    assert not list(tmp_path.iterdir())


def test_api_timeout_cleans_private_file(tmp_path):
    def fail(argv, **kwargs):
        raise subprocess.TimeoutExpired(argv, 2)
    api = XrayApi('xray', port=10899, directory=tmp_path, run=fail)
    with pytest.raises(LiveApplyError):
        api.validate({'outbounds': []})
    assert not list(tmp_path.iterdir())


def test_loopback_balancers_correlate_then_read_fresh(tmp_path):
    targets = {'one': 'first', 'two': ''}
    commands = []
    def run(args, *, cwd, **kwargs):
        commands.append(args)
        assert args[1:3] == ['-q', '--fail-early']
        assert args.count('--next') == 1
        assert len([a for a in args if a.startswith('http://127.0.0.1:18001/')]) == 2
        for i, (tag, target) in enumerate(targets.items()):
            assert Path(cwd, 'in' + str(i)).read_bytes()[7:] == tag.encode()
            def field(number, data):
                return bytes([number, len(data)]) + data
            msg = field(10, field(42, field(18, target.encode()) if target else b''))
            head = b'HTTP/2 200\r\nContent-Type: application/grpc\r\n\r\n'
            Path(cwd, 'out' + str(i)).write_bytes(
                head + b'\0' + len(msg).to_bytes(4, 'big') + msg + b'grpc-status: 0\r\n')
    api = XrayApi('fixture', port=18001, directory=tmp_path, run=run)
    api._batch = None
    seen = []
    api.target = lambda name: seen.append(name) or targets[name]
    assert api._read_targets(list(targets)) == targets
    targets['two'] = 'second'
    assert api._read_targets(list(targets)) == targets
    assert seen == list(targets) and len(commands) == 2
    assert not list(tmp_path.iterdir())


def test_incomplete_or_mismatched_observation_never_approves_a_switch(tmp_path):
    api = XrayApi('fixture', port=18001, directory=tmp_path, run=lambda *a, **kw: None)
    api._batch = True
    api.target = lambda name: name
    assert api._read_targets(['a', 'b']) == {'a': 'a', 'b': 'b'}
    assert api._batch is False
    api._batch = None
    api._batch_targets = lambda names: {'a': 'a', 'b': 'changed'}
    with pytest.raises(LiveApplyError):
        api._read_targets(['a', 'b'])
    assert api._batch is False
    assert not list(tmp_path.iterdir())


def test_require_complete_uncompressed_grpc_reply():
    from xray_live_apply import _read_balancer_reply
    ok = (b'HTTP/2 200\r\ncontent-type: application/grpc\r\n\r\n'
          b'\0\0\0\0\4\n\2*\0grpc-status: 0\r\n')
    assert _read_balancer_reply(ok) == ''
    for bad in (ok[:-3], ok.replace(b'200', b'403'), ok + b'extra',
                ok.replace(b'status: 0', b'status: 1'), ok.replace(b'\4\n', b'\5\n'),
                ok.replace(b'\n\2*', b'\n\2!'), ok.replace(b'\0', b'\1', 1)):
        with pytest.raises(ValueError):
            _read_balancer_reply(bad)


def test_bounded_profile_contains_only_counters(tmp_path):
    import json
    from proxy_apply_coordinator import recovery_profile, recovery_phase
    @recovery_phase('screen')
    def check(value):
        return value
    with recovery_profile(tmp_path):
        check('fake-private-argument')
        check('again')
    saved = (tmp_path / 'last-recovery.json').read_text()
    assert 'fake-private-argument' not in saved
    assert json.loads(saved)['phases']['screen'][0] == 2
    with recovery_profile(tmp_path):
        check('next')
    assert json.loads((tmp_path / 'last-recovery.json').read_text())['phases']['screen'][0] == 1
