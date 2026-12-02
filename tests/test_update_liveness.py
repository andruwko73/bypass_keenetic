"""Interrupted updates must not outlive their process or router boot."""
import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app'))
import update_status


@pytest.fixture
def proc(tmp_path):
    root = tmp_path / 'proc'
    boot = root / 'sys/kernel/random/boot_id'
    boot.parent.mkdir(parents=True)
    boot.write_text('boot-current')
    return root


def process(proc, pid, ticks=100, argv=(b'/bin/sh', b'/opt/root/script.sh', b'-update')):
    root = proc / str(pid)
    root.mkdir()
    (root / 'stat').write_text(f'{pid} (name with spaces) S ' + ' '.join(['0'] * 18 + [str(ticks)] + ['0'] * 4))
    (root / 'cmdline').write_bytes(b'\0'.join(argv) + b'\0')


def running(**kw):
    return dict(running=True, command='update', started_at=100, updated_at=110,
                progress=3, target_version='v1.1094', **kw)


def test_legacy_usb_status_without_worker_is_interrupted(proc):
    result = update_status.reconcile_update_liveness(running(), now=200, proc_root=str(proc))
    assert result['running'] is False
    assert result['interruption_reason'] == 'updater_missing'
    assert result['progress'] == 3 and result['target_version'] == 'v1.1094'
    assert 'не подтверждено' in result['message']


def test_previous_boot_cannot_be_validated_by_reused_pid(proc):
    process(proc, 77)
    result = update_status.reconcile_update_liveness(
        running(boot_id='boot-previous', owner_pid=77, owner_start_ticks=100), now=120, proc_root=str(proc))
    assert not result['running'] and result['interruption_reason'] == 'router_reboot'


@pytest.mark.parametrize('age', [180, 1200, 7200])
def test_live_slow_usb_updater_not_stopped_by_elapsed_time(proc, age):
    process(proc, 77)
    status = running(boot_id='boot-current', owner_pid=77, owner_start_ticks=100)
    assert update_status.reconcile_update_liveness(status, now=110 + age, proc_root=str(proc))['running']


def test_bot_restart_does_not_hide_detached_legacy_update(proc):
    process(proc, 123)
    assert update_status.reconcile_update_liveness(running(), now=200, proc_root=str(proc))['running']


def test_same_pid_different_start_ticks_is_not_original_owner(proc):
    process(proc, 77, ticks=101, argv=(b'other-service',))
    result = update_status.reconcile_update_liveness(
        running(boot_id='boot-current', owner_pid=77, owner_start_ticks=100), now=200, proc_root=str(proc))
    assert not result['running']


def test_zombie_is_not_a_running_update_owner(proc):
    process(proc, 77, argv=())
    path = proc / '77/stat'
    path.write_text(path.read_text().replace(') S ', ') Z '))
    value = running(boot_id='boot-current', owner_pid=77, owner_start_ticks=100)
    assert not update_status.reconcile_update_liveness(value, now=200, proc_root=str(proc))['running']


@pytest.mark.parametrize('argv', [
    (b'python3', b'-c', b'import system_command_runtime; system_command_runtime.run_worker()'),
    (b'/bin/sh', b'/opt/root/backup-example/rollback.sh'),
    (b'python3', b'/opt/root/update-example/managed_state_snapshot.py', b'backup'),
    (b'python3', b'/opt/root/backup-example/.rollback-tools/managed_state_snapshot.py', b'restore'),
])
def test_worker_handover_remains_running(proc, argv):
    process(proc, 123, argv=argv)
    assert update_status.reconcile_update_liveness(running(owner_pid=999, owner_start_ticks=1), now=200, proc_root=str(proc))['running']


def test_startup_grace_and_unreadable_proc_do_not_invent_failure(proc, tmp_path):
    assert update_status.reconcile_update_liveness(running(), now=120, proc_root=str(proc))['running']
    assert update_status.reconcile_update_liveness(running(), now=200, proc_root=str(tmp_path / 'missing'))['running']


def test_clock_adjustment_without_boot_evidence_does_not_invent_reboot(proc):
    assert update_status.reconcile_update_liveness(running(), now=50, proc_root=str(proc))['running']


@pytest.mark.parametrize('invalid', [float('nan'), float('inf')])
def test_invalid_time_does_not_prove_worker_loss(proc, invalid):
    value = running()
    value['updated_at'] = invalid
    assert update_status.reconcile_update_liveness(value, now=200, proc_root=str(proc))['running']


def test_job_can_be_replaced_after_worker_loss_but_not_if_live(proc):
    job = dict(running=True, action='update', started_at=100)
    assert not update_status.command_job_running(job, now=200, proc_root=str(proc))
    process(proc, 123)
    assert update_status.command_job_running(job, now=10000, proc_root=str(proc))


def test_read_projection_does_not_change_disk_status_or_user_data(tmp_path, monkeypatch, proc):
    path = tmp_path / 'update_status.json'
    path.write_text(json.dumps(running()))
    before = path.read_bytes()
    actual = update_status.reconcile_update_liveness
    monkeypatch.setattr(update_status, 'reconcile_update_liveness', lambda value: actual(value, now=200, proc_root=str(proc)))
    assert not update_status.read_update_status(str(path))['running']
    assert path.read_bytes() == before
    assert update_status.read_update_status(str(path), reconcile=False)['running']


def test_owner_identity_has_no_storage_or_network_dependency(proc):
    process(proc, 77)
    assert update_status.update_owner_identity(77, str(proc)) == dict(boot_id='boot-current', owner_pid=77, owner_start_ticks=100)


def test_worker_claims_job_and_progress_before_execute(tmp_path, monkeypatch):
    import system_command_runtime
    job = tmp_path / 'telegram_command_job.json'
    status = tmp_path / 'update_status.json'
    job.write_text(json.dumps(dict(running=True, source='web', command='update', started_at=100)))
    status.write_text(json.dumps(running()))
    identity = dict(boot_id='worker-boot', owner_pid=77, owner_start_ticks=100)
    monkeypatch.setattr(update_status, 'update_owner_identity', lambda *a: identity)
    monkeypatch.setattr(system_command_runtime, '_finish_web_command', lambda *a: None)
    def execute(command, state, progress_callback=None):
        assert command == 'update'
        for path in (job, status):
            saved = json.loads(path.read_text())
            assert {k:saved[k] for k in identity} == identity
        return 0, 'done'
    assert system_command_runtime.run_worker(str(job), str(tmp_path/'result.json'),
                                             str(tmp_path/'web.json'), execute=execute) == 0
    assert not job.exists()
