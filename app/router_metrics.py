import os
import sys
import threading
import time


DEFAULT_HISTORY_LIMIT = 120
DEFAULT_WARN_BOT_RSS_KB = 65 * 1024
DEFAULT_CRITICAL_BOT_RSS_KB = 85 * 1024
XRAY_CMD_MARKER = 'xray run -c /opt/etc/xray/config.json'
DEFAULT_PID_CACHE_TTL = 30.0


def read_proc_text(path, max_bytes=16384):
    try:
        with open(path, 'r', encoding='utf-8', errors='ignore') as file:
            return file.read(max_bytes)
    except Exception:
        return ''


def parse_loadavg(text):
    parts = str(text or '').strip().split()
    values = []
    for index in range(3):
        try:
            values.append(float(parts[index]))
        except Exception:
            values.append(0.0)
    return tuple(values)


def read_loadavg(read_text=read_proc_text):
    return parse_loadavg(read_text('/proc/loadavg', max_bytes=256))


def parse_proc_stat_ticks(text):
    parts = str(text or '').strip().split()
    if not parts or parts[0] != 'cpu':
        return 0
    total = 0
    for value in parts[1:]:
        try:
            total += int(value)
        except Exception:
            pass
    return total


def read_system_ticks(read_text=read_proc_text):
    for line in read_text('/proc/stat', max_bytes=4096).splitlines():
        if line.startswith('cpu '):
            return parse_proc_stat_ticks(line)
    return 0


def parse_process_ticks(stat_text):
    try:
        tail = str(stat_text or '').rsplit(')', 1)[1].strip().split()
        return int(tail[11]) + int(tail[12])
    except Exception:
        return 0


def process_ticks(pid, read_text=read_proc_text):
    return parse_process_ticks(read_text(f'/proc/{pid}/stat', max_bytes=4096))


def parse_process_rss_kb(status_text):
    for line in str(status_text or '').splitlines():
        if line.startswith('VmRSS:'):
            parts = line.split()
            if len(parts) >= 2:
                try:
                    return int(parts[1])
                except Exception:
                    return 0
    return 0


def process_rss_kb(pid, read_text=read_proc_text):
    return parse_process_rss_kb(read_text(f'/proc/{pid}/status', max_bytes=8192))


def find_pid_by_cmdline(marker, proc_root='/proc', read_text=read_proc_text):
    marker = str(marker or '')
    if not marker:
        return None
    try:
        entries = os.listdir(proc_root)
    except Exception:
        return None
    for entry in entries:
        if not entry.isdigit():
            continue
        cmdline = read_text(os.path.join(proc_root, entry, 'cmdline'), max_bytes=4096)
        if marker in cmdline.replace('\x00', ' '):
            try:
                return int(entry)
            except Exception:
                return None
    return None


def pid_matches_cmdline(pid, marker, proc_root='/proc', read_text=read_proc_text):
    try:
        pid_value = int(pid)
    except Exception:
        return False
    if pid_value <= 0:
        return False
    marker = str(marker or '')
    if not marker:
        return False
    cmdline = read_text(os.path.join(proc_root, str(pid_value), 'cmdline'), max_bytes=4096)
    return marker in cmdline.replace('\x00', ' ')


def _cpu_percent(current_ticks, previous, current_system_ticks):
    if not previous:
        return 0.0
    previous_ticks, previous_system_ticks = previous
    process_delta = max(0, int(current_ticks or 0) - int(previous_ticks or 0))
    system_delta = max(0, int(current_system_ticks or 0) - int(previous_system_ticks or 0))
    if not system_delta:
        return 0.0
    return round((process_delta / float(system_delta)) * 100.0, 2)


def _process_snapshot(name, pid, current_system_ticks, previous):
    if not pid:
        return {
            'name': name,
            'pid': None,
            'running': False,
            'rss_kb': 0,
            'cpu_percent': 0.0,
            'ticks': 0,
        }
    raw = read_proc_text(f'/proc/{pid}/stat', max_bytes=4096)
    ticks = parse_process_ticks(raw)
    try:
        fields = raw.rsplit(')', 1)[1].split()
        start = int(fields[19])
        reaped = int(fields[13]) + int(fields[14])
    except (IndexError, ValueError):
        start, reaped = None, 0
    same_process = previous and previous[2:4] == (pid, start) and start is not None
    prior = previous[:2] if same_process else None
    prior_total = (previous[4], previous[1]) if same_process else None
    return {
        'name': name,
        'pid': int(pid),
        'running': True,
        'rss_kb': process_rss_kb(pid),
        'cpu_percent': _cpu_percent(ticks, prior, current_system_ticks),
        'with_children': _cpu_percent(ticks + reaped, prior_total, current_system_ticks),
        'cursor': (ticks, current_system_ticks, pid, start, ticks + reaped),
        'ticks': ticks,
    }


def _service_python(start):
    # Never return arguments, paths or the launcher source to an HTTP client.
    args = getattr(sys, 'orig_argv', ())
    mode = 'unknown'
    if len(args) >= 4 and args[1] == '-c' and 'runpy.run_path(' in args[2] and args[3] == '/opt/etc/bot/main.py':
        mode = 'runpy'
    elif len(args) >= 2 and args[1] == '/opt/etc/bot/main.py':
        mode = 'direct'
    age = None
    try:
        uptime = time.clock_gettime(time.CLOCK_BOOTTIME)
        age = max(0, int(uptime - start / os.sysconf('SC_CLK_TCK')))
    except (AttributeError, TypeError, ValueError, ZeroDivisionError, OSError):
        pass
    return {'launch': mode, 'python': '.'.join(map(str, sys.version_info[:3])), 'age_seconds': age}


class RouterMetricsRuntime:
    def __init__(
        self,
        *,
        history_limit=DEFAULT_HISTORY_LIMIT,
        warn_bot_rss_kb=DEFAULT_WARN_BOT_RSS_KB,
        critical_bot_rss_kb=DEFAULT_CRITICAL_BOT_RSS_KB,
        warn_load1=3.0,
        pid_cache_ttl=DEFAULT_PID_CACHE_TTL,
        time_provider=time.time,
    ):
        self.history_limit = max(10, int(history_limit or DEFAULT_HISTORY_LIMIT))
        self.warn_bot_rss_kb = int(warn_bot_rss_kb or 0)
        self.critical_bot_rss_kb = int(critical_bot_rss_kb or 0)
        self.warn_load1 = float(warn_load1 or 0.0)
        self.pid_cache_ttl = max(0.0, float(pid_cache_ttl or 0.0))
        self.time_provider = time_provider
        self._lock = threading.Lock()
        self._previous = {}
        self._history = []
        self._pid_cache = {}

    def _pid_by_cmdline(self, name, marker, now):
        cache = self._pid_cache.get(name) or {}
        cached_pid = cache.get('pid')
        cached_at = float(cache.get('timestamp') or 0.0)
        if (
            self.pid_cache_ttl > 0 and
            now - cached_at < self.pid_cache_ttl and
            (cached_pid is None or pid_matches_cmdline(cached_pid, marker))
        ):
            return cached_pid
        pid = find_pid_by_cmdline(marker)
        self._pid_cache[name] = {'timestamp': now, 'pid': pid}
        return pid

    def snapshot(self, *, include_history=True):
        with self._lock:
            now = float(self.time_provider())
            load1, load5, load15 = read_loadavg()
            system_ticks = read_system_ticks()
            bot_pid = os.getpid()
            xray_pid = self._pid_by_cmdline('xray', XRAY_CMD_MARKER, now)
            bot = _process_snapshot('bot', bot_pid, system_ticks, self._previous.get('bot'))
            xray = _process_snapshot('xray', xray_pid, system_ticks, self._previous.get('xray'))
            self._previous['bot'] = bot.pop('cursor', None)
            if self._previous['bot']:
                bot.update(_service_python(self._previous['bot'][3]))
            if xray.get('running'):
                self._previous['xray'] = xray.pop('cursor', None)
            else:
                self._previous.pop('xray', None)
            sample = {
                'timestamp': now,
                'load1': load1,
                'load5': load5,
                'load15': load15,
                'bot_rss_kb': bot.get('rss_kb') or 0,
                'bot_cpu_percent': bot.get('cpu_percent') or 0.0,
                'bot_with_children_cpu_percent': bot.get('with_children') or 0.0,
                'xray_rss_kb': xray.get('rss_kb') or 0,
                'xray_cpu_percent': xray.get('cpu_percent') or 0.0,
            }
            if include_history:
                self._history.append(sample)
                if len(self._history) > self.history_limit:
                    self._history = self._history[-self.history_limit:]
                history_samples = list(self._history)
            else:
                history_samples = list(self._history[-self.history_limit + 1:]) + [sample]
            bot_rss_values = [int(item.get('bot_rss_kb') or 0) for item in history_samples if item.get('bot_rss_kb')]
            xray_rss_values = [int(item.get('xray_rss_kb') or 0) for item in history_samples if item.get('xray_rss_kb')]
            load_values = [float(item.get('load1') or 0.0) for item in history_samples]
            payload = {
                'timestamp': now,
                'load': {'load1': load1, 'load5': load5, 'load15': load15},
                'processes': {'bot': bot, 'xray': xray},
                'thresholds': {
                    'warn_bot_rss_kb': self.warn_bot_rss_kb,
                    'critical_bot_rss_kb': self.critical_bot_rss_kb,
                    'warn_load1': self.warn_load1,
                },
                'summary': {
                    'samples': len(history_samples),
                    'bot_rss_min_kb': min(bot_rss_values) if bot_rss_values else 0,
                    'bot_rss_max_kb': max(bot_rss_values) if bot_rss_values else 0,
                    'xray_rss_min_kb': min(xray_rss_values) if xray_rss_values else 0,
                    'xray_rss_max_kb': max(xray_rss_values) if xray_rss_values else 0,
                    'load1_max': max(load_values) if load_values else 0.0,
                },
            }
            if include_history:
                payload['history'] = history_samples
            return payload

def claim_memory_restart(interval, *, path='/tmp/bypass-memory-restart', now=None, boot=None):
    """Throttle across service restarts using a boot-local, monotonic clock.

    A damaged record starts one conservative cooldown. An unavailable store
    cannot authorize an unattended restart. One main process holds the bot lock.
    """
    import math
    import tempfile

    now = time.monotonic() if now is None else now
    boot = boot or read_proc_text('/proc/sys/kernel/random/boot_id').strip() or 'tmp'
    allowed = True
    try:
        with open(path, encoding='ascii') as stream:
            previous, stamp = stream.read(128).split()
        then = float(stamp)
        if not math.isfinite(then) or then < 0 or (previous == boot and then > now):
            allowed = False
        elif previous == boot and now - then < interval:
            return False
    except FileNotFoundError:
        pass
    except (ValueError, OSError):
        allowed = False
    fd, temp = tempfile.mkstemp(dir=os.path.dirname(path), prefix='.bk-restart-')
    try:
        with os.fdopen(fd, 'w', encoding='ascii') as stream:
            stream.write(f'{boot} {now!r}\n')
        os.replace(temp, path)
    finally:
        try:
            os.unlink(temp)
        except FileNotFoundError:
            pass
    return allowed
