"""Real transaction/runtime recovery with synthetic keys and isolated files."""
from copy import deepcopy
import json

import pytest

from test_proxy_live_runtime import setup, apply
from proxy_live_runtime import RuntimeStateChanged
from proxy_apply_coordinator import StaleApply
from xray_live_apply import LiveApplyError


def reconcile(runtime, current, identity, *, restart=None):
    calls = []
    def load():
        calls.append('restart')
        identity[0] += ':new'
        runtime.api.load(json.loads(runtime.config_path.read_bytes()))
        return True
    with runtime.coordinator.mutation(manual=True) as ticket:
        reason = runtime.reconcile_manual(current, ticket=ticket, restart=restart or load)
    return reason, calls


@pytest.mark.parametrize('failure', ['receipt_missing', 'receipt_invalid', 'process_changed',
                                   'process_missing', 'logical_changed', 'config_changed', 'runtime_changed'])
def test_manual_recovers_positive_mismatch_without_network_then_applies(setup, failure):
    runtime, current, identity = setup
    if failure == 'receipt_missing':
        runtime.receipt_path.unlink()
    elif failure == 'receipt_invalid':
        runtime.receipt_path.write_text('{')
    elif failure == 'process_changed':
        identity[0] += ':external'
    elif failure == 'process_missing':
        identity[0] = ''
    elif failure == 'logical_changed':
        current = deepcopy(current)
        current['outbounds'][0]['settings']['synthetic'] = 'saved-other-key'
    elif failure == 'config_changed':
        runtime.config_path.write_text('{}')
    else:
        runtime.api.overrides['bypass-choice-proxy-vless'] = 'unknown'
    with runtime.coordinator.lock, pytest.raises(RuntimeStateChanged) as error:
        runtime.require_confirmed(current)
    assert error.value.code == failure
    reason, calls = reconcile(runtime, current, identity)
    assert reason == failure and calls == ['restart']
    with runtime.coordinator.lock:
        runtime.require_confirmed(current)
    assert not runtime.pending_path.exists() and not runtime.bundle.pending()
    assert runtime.attestation.evidence('vless', observed_fingerprint=runtime._receipt()['observed']).healthy is None
    def no_network():
        pytest.fail('Manual intent must not depend on Telegram or old key reachability')
    desired = deepcopy(current)
    desired['outbounds'][0]['settings']['synthetic'] = 'manually-selected'
    with runtime.coordinator.mutation(manual=True) as ticket:
        assert runtime.try_apply('vless', 'manually-selected', current=current, desired=desired,
                                 ticket=ticket, verify=no_network, precheck=no_network,
                                 require_health=False) == 'hot'
    assert runtime._receipt()['logical'] == desired


def test_confirmed_runtime_has_no_restart_or_health_fabrication(setup):
    runtime, current, identity = setup
    before = runtime.receipt_path.read_bytes()
    assert reconcile(runtime, current, identity) == (None, [])
    assert runtime.receipt_path.read_bytes() == before


@pytest.mark.parametrize('kind', ['api', 'storage', 'journal', 'pending'])
def test_uncertainty_never_authorizes_restart(setup, monkeypatch, kind):
    runtime, current, identity = setup
    calls = []
    if kind == 'api':
        monkeypatch.setattr(runtime, '_observe', lambda *_: (_ for _ in ()).throw(LiveApplyError('API failed')))
    elif kind == 'storage':
        monkeypatch.setattr(runtime, '_receipt', lambda: (_ for _ in ()).throw(OSError('disk failed')))
    elif kind == 'journal':
        runtime.bundle.prepare({runtime.key_paths['vless']: b'new'})
    else:
        runtime.pending_path.write_text('{}')
    with pytest.raises((LiveApplyError, OSError)):
        reconcile(runtime, current, identity, restart=lambda: calls.append(1))
    assert not calls


def test_failed_reload_rolls_back_config_with_bounded_restart(setup):
    runtime, current, identity = setup
    runtime.receipt_path.unlink()
    before = runtime.config_path.read_bytes()
    calls = []
    def fail():
        calls.append('restart')
        return len(calls) == 2
    with pytest.raises(LiveApplyError, match='previous config restored'):
        reconcile(runtime, current, identity, restart=fail)
    assert calls == ['restart', 'restart']
    assert runtime.config_path.read_bytes() == before
    assert not runtime.bundle.pending() and not runtime.pending_path.exists()


def test_lost_rollback_keeps_marker_and_blocks_next_attempt(setup):
    runtime, current, identity = setup
    runtime.receipt_path.unlink()
    calls = []
    with pytest.raises(LiveApplyError, match='uncertain'):
        reconcile(runtime, current, identity, restart=lambda: calls.append(1) or False)
    assert calls == [1, 1] and runtime.pending_path.exists()
    with pytest.raises(LiveApplyError, match='earlier transaction'):
        reconcile(runtime, current, identity, restart=lambda: pytest.fail('Repeated restart'))


def test_candidate_validation_failure_does_not_restart_or_modify(setup, monkeypatch):
    runtime, current, identity = setup
    runtime.receipt_path.unlink()
    before = runtime.config_path.read_bytes()
    monkeypatch.setattr(runtime.api, 'validate', lambda *_: (_ for _ in ()).throw(LiveApplyError('invalid')))
    with pytest.raises(LiveApplyError, match='invalid'):
        reconcile(runtime, current, identity, restart=lambda: pytest.fail('Must not restart'))
    assert runtime.config_path.read_bytes() == before and not runtime.pending_path.exists()


def test_new_manual_intent_during_validation_does_not_restart(setup, monkeypatch):
    runtime, current, identity = setup
    runtime.receipt_path.unlink()
    monkeypatch.setattr(runtime.api, 'validate', lambda *_: runtime.coordinator.request_manual())
    with pytest.raises(StaleApply):
        reconcile(runtime, current, identity, restart=lambda: pytest.fail('Stale restart'))
    assert not runtime.pending_path.exists()


def test_changed_process_during_observation_is_not_accepted(setup, monkeypatch):
    runtime, current, identity = setup
    original = runtime._observe
    def changed(targets):
        result = original(targets)
        identity[0] += ':new'
        return result
    monkeypatch.setattr(runtime, '_observe', changed)
    with runtime.coordinator.lock, pytest.raises(RuntimeStateChanged) as error:
        runtime.require_confirmed(current)
    assert error.value.code == 'process_changed'


def test_invalid_receipt_does_not_prevent_controlled_startup(setup):
    runtime, current, identity = setup
    runtime.receipt_path.write_text('{')
    with runtime.coordinator.lock:
        runtime.recover_files_before_startup()
        candidate = runtime.config_for_load(current)
        runtime.config_path.write_text(json.dumps(candidate))
        runtime.api.load(candidate)
        previous = identity[0]
        identity[0] += ':startup'
        runtime.register_controlled_load(current, previous_identity=previous, generation=1)
        runtime.require_confirmed(current)


def test_hot_apply_updates_config_used_for_later_restart_confirmation(setup, monkeypatch):
    from test_proxy_control_integration import bot_function
    runtime, current, identity = setup
    desired = deepcopy(current)
    desired['outbounds'][0]['settings']['synthetic'] = 'new'
    env = {'proxy_live_backend': runtime, 'proxy_apply_control': runtime.coordinator,
           '_logical_proxy_config': lambda overrides=None: desired if overrides else current,
           '_restart_cold_key_runtime': lambda *_: pytest.fail('Healthy hot path restarted'),
           '_write_runtime_log': lambda *_: None,
           '_proxy_apply_settings': lambda: {'vless': {'label': 'Vless 1'}},
           '_live_key_data_check': lambda *_: pytest.fail('Manual network check'),
           '_live_key_precheck': lambda *_: pytest.fail('Manual candidate check'),
           'proxy_live_prepared_config': current}
    from unittest.mock import Mock
    confirmed = Mock(wraps=runtime.require_confirmed)
    monkeypatch.setattr(runtime, 'require_confirmed', confirmed)
    operation = bot_function('_try_live_key_apply', env)
    with runtime.coordinator.mutation(manual=True):
        assert 'без перезапуска' in operation('vless', 'new', require_health=False)
    assert env['proxy_live_prepared_config'] == desired
    confirmed.assert_called_once_with(current)


@pytest.mark.parametrize('ready,polling', [(False,False), (True,False), (True,True)])
def test_running_bot_is_not_evidence_of_telegram_access(ready, polling):
    from web_form_template import _topbar_status_item
    result = _topbar_status_item({}, {}, '', False, bot_ready=ready, bot_polling=polling)
    assert result[0] == 'info' and result[1] == 'Статус обновляется'
