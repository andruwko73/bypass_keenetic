"""Real snapshot copies and bounded pre-install shell work, outside /opt."""
import os
from pathlib import Path
import re
import shutil
import shlex
import subprocess
import sys
import tempfile
import time

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'app'))
import managed_state_snapshot as snapshot


@pytest.mark.parametrize('linked_opt', [False, True])
def test_progress_copy_preserves_large_data_modes_and_snapshot_contract(tmp_path, linked_opt):
    storage = tmp_path / 'storage-root'
    storage.mkdir()
    if linked_opt:
        opt = tmp_path / 'opt'
        try:
            opt.symlink_to(storage, target_is_directory=True)
        except OSError:
            pytest.skip('Directory symlinks unavailable on this host')
    else:
        opt = storage
    source = opt / 'etc/configuration'
    source.mkdir(parents=True)
    large = source / 'large-state'
    large.write_bytes(b'known-state\n' * 200000)
    small = source / 'settings'
    small.write_text('preserve-settings')
    os.chmod(small, 0o600)
    before = snapshot._path_content_state(str(source))
    events = []
    dest = tmp_path / 'saved'
    snapshot.backup_managed_state(dest, [source], progress=lambda done, total: events.append((done, total)))
    assert events[0] == (0, 1) and events[-1] == (1, 1)
    assert len(events) >= 6  # Copy and hash chunks both make actual progress.
    assert snapshot._path_content_state(str(source)) == before
    snapshot.verify_managed_state(dest, [source])
    large.write_text('rejected')
    snapshot.restore_managed_state(dest, [source])
    assert snapshot._path_content_state(str(source)) == before


def test_snapshot_crosses_real_filesystems_without_renaming_source(tmp_path):
    if os.name != 'posix' or not Path('/dev/shm').is_dir():
        pytest.skip('Separate tmpfs required for cross-filesystem coverage')
    with tempfile.TemporaryDirectory(prefix='bk-update-storage-', dir='/dev/shm') as directory:
        source = Path(directory) / 'settings'
        source.write_bytes(b'known-cross-filesystem-state' * 40000)
        if source.stat().st_dev == tmp_path.stat().st_dev:
            pytest.skip('Temporary directories share one filesystem')
        before = source.read_bytes()
        dest = tmp_path / 'on-another-filesystem'
        snapshot.backup_managed_state(dest, [source], progress=lambda *args: None)
        snapshot.verify_managed_state(dest, [source])
        source.write_bytes(b'rejected')
        snapshot.restore_managed_state(dest, [source])
        assert source.read_bytes() == before
def test_progress_failure_does_not_publish_a_complete_snapshot(tmp_path):
    source = tmp_path / 'settings'
    source.write_text('unchanged')
    dest = tmp_path / 'incomplete'
    def interrupted(done, total):
        raise OSError('synthetic slow/unavailable medium')
    with pytest.raises(OSError):
        snapshot.backup_managed_state(dest, [source], progress=interrupted)
    assert source.read_text() == 'unchanged'
    assert not (dest / 'manifest.json').exists()
    with pytest.raises(snapshot.ManagedStateSnapshotError):
        snapshot.verify_managed_state(dest, [source])


def test_preinstall_deadline_stops_slow_step_and_preserves_current_program(tmp_path):
    bash = r'C:\Program Files\Git\bin\bash.exe' if os.name == 'nt' else shutil.which('bash')
    assert bash and Path(bash).is_file()
    source = (ROOT / 'script.sh').read_text(encoding='utf-8')
    function = re.search(r'^run_update_prepare_step\(\) \{\n.*?^\}', source, re.M | re.S).group(0)
    program = tmp_path / 'current-program'
    program.write_text('working')
    function = function.replace('python3 -X utf8 - ', shlex.quote(sys.executable.replace('\\', '/')) + ' -X utf8 - ', 1)
    harness = function + '\nrun_update_prepare_step fixture 1 sleep 5\n'
    started = time.monotonic()
    result = subprocess.run([bash, '-s'], input=harness, text=True, encoding='utf-8',
                            capture_output=True, timeout=4)
    assert result.returncode == 124
    assert time.monotonic() - started < 4
    assert 'Установка файлов не начата' in result.stdout
    assert program.read_text() == 'working'


@pytest.mark.parametrize('code', [0, 7])
def test_deadline_forwards_actual_progress_and_child_result(code):
    bash = r'C:\Program Files\Git\bin\bash.exe' if os.name == 'nt' else shutil.which('bash')
    source = (ROOT / 'script.sh').read_text(encoding='utf-8')
    function = re.search(r'^run_update_prepare_step\(\) \{\n.*?^\}', source, re.M | re.S).group(0)
    function = function.replace('python3 -X utf8 - ', shlex.quote(sys.executable.replace('\\', '/')) + ' -X utf8 - ', 1)
    harness = function + f'''\nrun_update_prepare_step fixture 5 sh -c 'printf "copy-progress\\n"; exit {code}'\n'''
    result = subprocess.run([bash, '-s'], input=harness, text=True, encoding='utf-8', capture_output=True, timeout=5)
    assert result.returncode == code and 'copy-progress' in result.stdout


@pytest.mark.skipif(os.name != 'posix', reason='POSIX process-group termination')
def test_interrupted_wrapper_stops_its_own_child_group(tmp_path):
    import signal
    source = (ROOT / 'script.sh').read_text(encoding='utf-8')
    code = source.split("<<'PREPARE_PY'\n", 1)[1].split('\nPREPARE_PY', 1)[0]
    pid_file = tmp_path / 'owned-child.pid'
    process = subprocess.Popen([sys.executable, '-X', 'utf8', '-', 'fixture', '60',
                                'sh', '-c', 'echo $$ > "$1"; sleep 20', 'sh', str(pid_file)],
                               stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    process.stdin.write(code.encode());process.stdin.close()
    try:
        deadline = time.monotonic() + 3
        while not pid_file.exists() and time.monotonic() < deadline:
            time.sleep(.02)
        assert pid_file.is_file()
        child = int(pid_file.read_text())
        process.send_signal(signal.SIGTERM)
        assert process.wait(timeout=8) == 143
        with pytest.raises(ProcessLookupError):
            os.kill(child, 0)
    finally:
        if process.poll() is None:
            process.kill();process.wait(timeout=3)


@pytest.mark.skipif(os.name != 'posix', reason='POSIX child group and broken pipe')
def test_lost_progress_reader_does_not_leave_running_child(tmp_path):
    source = (ROOT / 'script.sh').read_text(encoding='utf-8')
    code = source.split("<<'PREPARE_PY'\n", 1)[1].split('\nPREPARE_PY', 1)[0]
    pid_file = tmp_path / 'owned-child.pid'
    process = subprocess.Popen([sys.executable, '-X', 'utf8', '-', 'fixture', '60',
                                'sh', '-c', 'echo $$ > "$1"; printf "ready\\n"; sleep 20', 'sh', str(pid_file)],
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    process.stdout.close()
    process.stdin.write(code.encode());process.stdin.close()
    try:
        assert process.wait(timeout=5) != 0
        assert pid_file.is_file()
        with pytest.raises(ProcessLookupError):
            os.kill(int(pid_file.read_text()), 0)
    finally:
        if process.poll() is None:
            process.kill();process.wait(timeout=3)
