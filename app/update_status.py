import json
import math
import os
import re
import time


UPDATE_STATUS_PATH = '/opt/etc/bot/update_status.json'
WEB_COMMAND_STATE_PATH = '/opt/etc/bot/web_command_state.json'
COMMAND_JOB_PATH = '/opt/etc/bot/telegram_command_job.json'
UPDATE_COMMANDS = {'update', 'update_fork', 'update_independent', 'update_no_bot', 'install', 'rollback_update'}
TARGET_VERSION_RE = re.compile(r'^v?[0-9][0-9A-Za-z._-]{0,40}$')
OWNER_GRACE_SECONDS = 45


def _proc_text(path, limit=4096):
    with open(path, 'r', encoding='utf-8') as file:
        return file.read(limit)


def _process_start_ticks(pid, proc_root='/proc'):
    fields = _proc_text(os.path.join(proc_root, str(int(pid)), 'stat')).rsplit(')', 1)[1].split()
    if fields[0] in ('Z', 'X'):
        return 0
    return int(fields[19])


def update_owner_identity(pid=None, proc_root='/proc'):
    """Identify the writer without depending on wall clock or storage kind."""
    try:
        pid = os.getpid() if pid is None else int(pid)
        boot = _proc_text(os.path.join(proc_root, 'sys/kernel/random/boot_id'), 100).strip()
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', boot) or pid <= 1:
            return {}
        return {'boot_id': boot, 'owner_pid': pid,
                'owner_start_ticks': _process_start_ticks(pid, proc_root)}
    except (OSError, ValueError, IndexError, TypeError):
        return {}


def update_process_liveness(status, *, now=None, proc_root='/proc'):
    """Return alive/dead/reboot/unknown; never kill a process or repair files."""
    if not status.get('running'):
        return 'dead'
    try:
        boot = _proc_text(os.path.join(proc_root, 'sys/kernel/random/boot_id'), 100).strip()
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,80}', boot):
            return 'unknown'
        previous_boot = status.get('boot_id')
        if (isinstance(previous_boot, str) and re.fullmatch(r'[A-Za-z0-9_-]{1,80}', previous_boot)
                and previous_boot != boot):
            return 'reboot'
        owner = int(status.get('owner_pid') or 0)
        ticks = int(status.get('owner_start_ticks') or 0)
        if owner > 1 and ticks > 0:
            try:
                if _process_start_ticks(owner, proc_root) == ticks:
                    return 'alive'
            except FileNotFoundError:
                pass
        now = time.time() if now is None else float(now)
        updated = float(status.get('updated_at') or status.get('started_at') or 0)
        if not math.isfinite(now) or not math.isfinite(updated) or updated <= 0 or now - updated < OWNER_GRACE_SECONDS:
            return 'unknown'
        # Old releases have no owner identity. They must also survive an
        # ordinary bot restart while a detached updater continues running.
        uncertain = False
        entries = os.listdir(proc_root)
        if len(entries) > 8192:
            return 'unknown'
        for entry in entries:
            if not entry.isdigit():
                continue
            try:
                with open(os.path.join(proc_root, entry, 'cmdline'), 'rb') as file:
                    argv = file.read(65536).split(b'\0')
            except FileNotFoundError:
                continue
            except OSError:
                uncertain = True
                continue
            if ((b'-update' in argv and any(a.endswith(b'/script.sh') or a == b'script.sh' for a in argv))
                    or any(a.endswith(b'/rollback.sh') for a in argv)
                    or any(a.endswith(b'/managed_state_snapshot.py') and
                           (b'/update-' in a or b'/backup-' in a) for a in argv)
                    or any(b'system_command_runtime' in a and b'run_worker(' in a for a in argv)):
                return 'alive'
        return 'unknown' if uncertain else 'dead'
    except (OSError, ValueError, IndexError, TypeError):
        return 'unknown'


def reconcile_update_liveness(status, *, now=None, proc_root='/proc'):
    """Project interrupted progress as an error, never as a successful update."""
    result = normalize_update_status(status)
    if not result.get('running') or result.get('command') not in UPDATE_COMMANDS:
        return result
    liveness = update_process_liveness(result, now=now, proc_root=proc_root)
    if liveness not in ('dead', 'reboot'):
        return result
    result.update(running=False, progress_label='Прервано',
                  finished_at=time.time() if now is None else float(now),
                  interruption_reason='router_reboot' if liveness == 'reboot' else 'updater_missing',
                  message=('Обновление прервано перезагрузкой роутера. Результат не подтверждён.'
                           if liveness == 'reboot' else
                           'Процесс обновления завершился без результата. Обновление не подтверждено.'))
    return result


def command_job_running(state, *, stale_after=1800, now=None, proc_root='/proc'):
    now = time.time() if now is None else float(now)
    try:
        started = float(state.get('started_at') or 0)
    except (ValueError, TypeError):
        return False
    if not state.get('running') or not started:
        return False
    command = str(state.get('command') or state.get('action') or '').lstrip('-')
    if command in UPDATE_COMMANDS:
        value = dict(state, command=command)
        liveness = update_process_liveness(value, now=now, proc_root=proc_root)
        if liveness in ('dead', 'reboot'):
            return False
        if liveness == 'alive':
            return True
    return now - started < stale_after


def _target_version(value):
    value = str(value or '').strip()
    return value if TARGET_VERSION_RE.fullmatch(value) else ''


def _default_status():
    return {
        'running': False,
        'command': '',
        'progress': 0,
        'progress_label': '',
        'message': '',
        'target_version': '',
        'started_at': 0,
        'updated_at': 0,
        'finished_at': 0,
    }


def normalize_update_status(value):
    status = _default_status()
    if isinstance(value, dict):
        status.update(value)
    try:
        status['progress'] = max(0, min(100, int(status.get('progress') or 0)))
    except Exception:
        status['progress'] = 0
    status['target_version'] = _target_version(status.get('target_version'))
    return status


def read_update_status(path=UPDATE_STATUS_PATH, *, reconcile=True):
    try:
        with open(path, 'r', encoding='utf-8') as file:
            value = normalize_update_status(json.load(file))
        return reconcile_update_liveness(value) if reconcile else value
    except Exception:
        return _default_status()


def _read_json(path):
    try:
        with open(path, 'r', encoding='utf-8') as file:
            value = json.load(file)
        return value if isinstance(value, dict) else {}
    except Exception:
        return {}


def _write_json(path, value):
    try:
        directory = os.path.dirname(path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        tmp_path = path + '.tmp'
        with open(tmp_path, 'w', encoding='utf-8') as file:
            json.dump(value, file, ensure_ascii=False, separators=(',', ':'))
        os.replace(tmp_path, path)
        return True
    except Exception:
        return False


def sync_web_command_state(
    status,
    *,
    web_state_path=WEB_COMMAND_STATE_PATH,
    job_path=COMMAND_JOB_PATH,
):
    try:
        import web_command_state
    except Exception:
        return False
    state = _read_json(web_state_path)
    job = _read_json(job_path)
    matches = web_command_state.update_state_matches_command(state, status, job)
    if not matches:
        return False
    state_changed = web_command_state.reconcile_update_state(state, status, job)
    if state_changed and not _write_json(web_state_path, state):
        return False
    job_changed = bool(not status.get('running') and job.get('running'))
    if job_changed:
        job['running'] = False
        job['finished_at'] = float(status.get('finished_at') or time.time())
        _write_json(job_path, job)
    return state_changed or job_changed


def write_update_status(
    *,
    command,
    running=True,
    progress=0,
    progress_label='',
    message='',
    target_version=None,
    started_at=None,
    path=UPDATE_STATUS_PATH,
    time_provider=time.time,
    sync_web=False,
    web_state_path=WEB_COMMAND_STATE_PATH,
    job_path=COMMAND_JOB_PATH,
    owner_pid=None,
):
    now = float(time_provider())
    current = read_update_status(path, reconcile=False)
    if started_at is None:
        started_at = current.get('started_at') if current.get('running') and current.get('command') == command else now
    try:
        same_run = bool(
            current.get('running')
            and current.get('command') == command
            and abs(float(current.get('started_at') or 0) - float(started_at or 0)) <= 10
        )
    except (TypeError, ValueError):
        same_run = False
    try:
        requested_progress = max(0, min(100, int(progress or 0)))
    except (TypeError, ValueError):
        requested_progress = 0
    if running and same_run and int(current.get('progress') or 0) > requested_progress:
        progress = current.get('progress') or 0
        progress_label = current.get('progress_label') or progress_label
        message = current.get('message') or message
    if target_version is None and same_run:
        target_version = current.get('target_version', '')
    status = normalize_update_status({
        'running': bool(running),
        'command': command,
        'progress': progress,
        'progress_label': progress_label,
        'message': message,
        'target_version': target_version,
        'started_at': started_at or now,
        'updated_at': now,
        'finished_at': 0 if running else now,
    })
    if running:
        status.update(update_owner_identity(owner_pid))
    _write_json(path, status)
    if sync_web:
        sync_web_command_state(status, web_state_path=web_state_path, job_path=job_path)
    return status


def finish_update_status(
    command,
    message='',
    *,
    progress=100,
    path=UPDATE_STATUS_PATH,
    sync_web=False,
    web_state_path=WEB_COMMAND_STATE_PATH,
    job_path=COMMAND_JOB_PATH,
):
    return write_update_status(
        command=command,
        running=False,
        progress=progress,
        progress_label='Завершено',
        message=message,
        path=path,
        sync_web=sync_web,
        web_state_path=web_state_path,
        job_path=job_path,
    )
