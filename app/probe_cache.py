import hashlib
import json
import os
import tempfile
import threading
import time
from contextlib import contextmanager

from web_status_builder import youtube_probe_state


KEY_PROBE_CACHE_PATH = '/opt/etc/bot/key_probe_cache.json'
KEY_PROBE_CACHE_TTL = 3600
KEY_PROBE_FAILURE_TTL = 300
KEY_PROBE_MIN_WRITE_INTERVAL = 30
KEY_PROBE_CACHE_SCHEMA_VERSION = 9
KEY_PROBE_COMPAT_SCHEMA_VERSIONS = (6, 7, 8, 9)
KEY_PROBE_SUCCESS_DOWNGRADE_GRACE = 300
KEY_PROBE_ERROR_TEXT_MAX_CHARS = 120
PROBE_VERIFICATION_SCREENING = 'screening'
PROBE_VERIFICATION_RUNTIME = 'runtime'
TELEGRAM_REASON_CODES = frozenset((
    'connect_timeout', 'read_timeout', 'timeout', 'tls_error',
    'http_status', 'api_invalid', 'unknown',
))
TELEGRAM_PROBE_SOURCES = frozenset(('screening', 'runtime', 'runtime_confirm', 'live_polling'))
KEY_PROBE_CACHE_LOCK_ROOT = ''
KEY_PROBE_CACHE_LOCK_TIMEOUT_SECONDS = 15.0
KEY_PROBE_CACHE_LOCK_POLL_SECONDS = 0.05
KEY_PROBE_CACHE_LOCK_STALE_SECONDS = 120.0
KEY_PROBE_CACHE_RECOVERY_SUFFIX = '.last-good'
KEY_PROBE_CACHE_RECOVERY_MIN_INTERVAL = 900
YOUTUBE_QUALITY_STABLE = 'stable'
YOUTUBE_QUALITY_FAST = 'fast'
YOUTUBE_QUALITY_DEFAULT_STABLE_LATENCY_MS = 2500
YOUTUBE_QUALITY_DEFAULT_FAST_LATENCY_MS = 1500
YOUTUBE_QUALITY_DEFAULT_1600P_MBPS = 25.0
YOUTUBE_QUALITY_DEFAULT_4K_MBPS = 45.0

_cache_lock = threading.RLock()


def service_checked_at(entry, field):
    """Never let another service or a metadata update refresh a probe."""
    for key in (field + '_checked_ts', field + '_ts', 'pair_checked_ts'):
        if key in entry:
            return entry[key]
    # A pre-split record with only one service has unambiguous provenance.
    other = 'yt' if field == 'tg' else 'tg'
    if any(k in entry for k in (other + '_checked_ts', other + '_ts', other + '_ok',
                                 'custom_times', 'custom_ts', 'custom', 'last_probe_kind')):
        return None
    return entry.get('ts')


class KeyProbeCacheLockTimeout(TimeoutError):
    """Raised instead of writing the cache without interprocess protection."""


class KeyProbeCacheLoadError(OSError):
    """Raised when an existing cache and its recovery are unreadable."""


def _key_probe_cache_lock_root():
    configured = str(KEY_PROBE_CACHE_LOCK_ROOT or '').strip()
    if configured:
        return configured
    router_tmp = '/opt/tmp'
    if os.name == 'posix' and os.path.isdir(router_tmp) and os.access(router_tmp, os.W_OK):
        return router_tmp
    return tempfile.gettempdir()


def key_probe_cache_lock_path():
    cache_path = os.path.abspath(str(KEY_PROBE_CACHE_PATH or 'key_probe_cache.json'))
    digest = hashlib.sha1(cache_path.encode('utf-8', errors='ignore')).hexdigest()[:16]
    return os.path.join(_key_probe_cache_lock_root(), f'bypass_key_probe_cache_{digest}.lock')


def _key_probe_cache_lock_owner_path(lock_path):
    return os.path.join(lock_path, 'owner.json')


def _read_key_probe_cache_lock_owner(lock_path):
    try:
        with open(_key_probe_cache_lock_owner_path(lock_path), 'r', encoding='utf-8') as file:
            value = json.load(file)
        return value if isinstance(value, dict) else {}
    except Exception:
        return {}


def _key_probe_cache_owner_is_alive(owner):
    if os.name != 'posix':
        return False
    try:
        pid = int((owner or {}).get('pid') or 0)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _key_probe_cache_lock_is_stale(lock_path, now=None):
    try:
        modified_at = os.path.getmtime(lock_path)
    except OSError:
        return False
    now = time.time() if now is None else float(now)
    if now - modified_at < max(1.0, float(KEY_PROBE_CACHE_LOCK_STALE_SECONDS or 0)):
        return False
    owner = _read_key_probe_cache_lock_owner(lock_path)
    return not _key_probe_cache_owner_is_alive(owner)


def _remove_key_probe_cache_lock(lock_path, *, token='', stale_only=False):
    if stale_only and not _key_probe_cache_lock_is_stale(lock_path):
        return False
    owner = _read_key_probe_cache_lock_owner(lock_path)
    if token and owner and str(owner.get('token') or '') != str(token):
        return False
    try:
        os.remove(_key_probe_cache_lock_owner_path(lock_path))
    except FileNotFoundError:
        pass
    except OSError:
        return False
    try:
        os.rmdir(lock_path)
        return True
    except FileNotFoundError:
        return True
    except OSError:
        return False


def _acquire_key_probe_cache_lock(timeout=None):
    timeout = (
        KEY_PROBE_CACHE_LOCK_TIMEOUT_SECONDS
        if timeout is None else max(0.0, float(timeout or 0))
    )
    deadline = time.monotonic() + max(0.0, float(timeout or 0))
    lock_path = key_probe_cache_lock_path()
    os.makedirs(os.path.dirname(lock_path), exist_ok=True)
    token = f'{os.getpid()}:{threading.get_ident()}:{time.time_ns()}'
    while True:
        try:
            os.mkdir(lock_path)
            try:
                with open(_key_probe_cache_lock_owner_path(lock_path), 'w', encoding='utf-8') as file:
                    json.dump(
                        {'pid': os.getpid(), 'created_at': time.time(), 'token': token},
                        file,
                        ensure_ascii=True,
                        separators=(',', ':'),
                    )
            except Exception:
                _remove_key_probe_cache_lock(lock_path, token=token)
                raise
            return lock_path, token
        except FileExistsError:
            if _remove_key_probe_cache_lock(lock_path, stale_only=True):
                continue
            if time.monotonic() >= deadline:
                raise KeyProbeCacheLockTimeout('key probe cache transaction lock timed out')
            time.sleep(max(0.01, float(KEY_PROBE_CACHE_LOCK_POLL_SECONDS or 0)))


@contextmanager
def key_probe_cache_transaction(timeout=None):
    """Serialize one complete load-modify-save transaction across processes."""
    with _cache_lock:
        lock_path, token = _acquire_key_probe_cache_lock(timeout=timeout)
        try:
            yield
        finally:
            _remove_key_probe_cache_lock(lock_path, token=token)


def hash_key(value):
    return hashlib.sha1((value or '').encode('utf-8', errors='ignore')).hexdigest()


def _read_key_probe_cache_file(path):
    with open(path, 'r', encoding='utf-8') as file:
        value = json.load(file)
    if not isinstance(value, dict):
        raise ValueError('key probe cache root must be an object')
    result = {}
    for key, entry in value.items():
        if not isinstance(entry, dict) or entry.get('schema') not in KEY_PROBE_COMPAT_SCHEMA_VERSIONS:
            continue
        entry['schema'] = KEY_PROBE_CACHE_SCHEMA_VERSION
        result[key] = entry
    return result


def load_key_probe_cache():
    recovery_path = f'{KEY_PROBE_CACHE_PATH}{KEY_PROBE_CACHE_RECOVERY_SUFFIX}'
    primary_error = None
    try:
        return _read_key_probe_cache_file(KEY_PROBE_CACHE_PATH)
    except FileNotFoundError as error:
        primary_error = error
        if not os.path.exists(recovery_path):
            return {}
    except (OSError, ValueError, TypeError) as error:
        primary_error = error
    try:
        return _read_key_probe_cache_file(recovery_path)
    except (OSError, ValueError, TypeError) as recovery_error:
        raise KeyProbeCacheLoadError(
            f'cannot read key probe cache or recovery: {KEY_PROBE_CACHE_PATH}'
        ) from (primary_error or recovery_error)


def _atomic_write_key_probe_cache(path, cache):
    directory = os.path.dirname(path)
    if directory:
        os.makedirs(directory, exist_ok=True)
    tmp_path = f'{path}.tmp.{os.getpid()}.{threading.get_ident()}'
    try:
        with open(tmp_path, 'w', encoding='utf-8') as file:
            # Encode a few entries at a time. Avoid thousands of tiny writes
            # without allocating a second copy of the entire cache.
            file.write('{')
            batch = {}
            for number, (key, entry) in enumerate(cache.items(), 1):
                batch[key] = entry
                if len(batch) == 4 or number == len(cache):
                    if number > len(batch):
                        file.write(',')
                    file.write(json.dumps(batch, ensure_ascii=False, separators=(',', ':'))[1:-1])
                    batch.clear()
            file.write('}')
            file.flush()
            try:
                os.fsync(file.fileno())
            except OSError:
                pass
        os.replace(tmp_path, path)
    finally:
        try:
            os.remove(tmp_path)
        except FileNotFoundError:
            pass
        except OSError:
            pass


def save_key_probe_cache(cache, *, force_recovery=False):
    recovery_path = f'{KEY_PROBE_CACHE_PATH}{KEY_PROBE_CACHE_RECOVERY_SUFFIX}'
    try:
        recovery_age = max(0.0, time.time() - os.path.getmtime(recovery_path))
    except OSError:
        recovery_age = float(KEY_PROBE_CACHE_RECOVERY_MIN_INTERVAL)
    if force_recovery or recovery_age >= float(KEY_PROBE_CACHE_RECOVERY_MIN_INTERVAL):
        _atomic_write_key_probe_cache(recovery_path, cache)
    _atomic_write_key_probe_cache(KEY_PROBE_CACHE_PATH, cache)


def _stored_probe_value(value):
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if value == 1:
            return True
        if value == 0:
            return False
        return None
    text = str(value).strip().casefold()
    if text in ('', 'unknown', 'none', 'null'):
        return None
    if text in ('1', 'true', 'yes', 'y', 'ok', 'success', 'passed', 'stable'):
        return True
    if text in ('0', 'false', 'no', 'n', 'fail', 'failed', 'error', 'unstable'):
        return False
    return None


def _stored_float(value, digits=2):
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return None
    if numeric < 0:
        return None
    return round(numeric, int(digits))


def _stored_int(value):
    numeric = _stored_float(value, digits=0)
    if numeric is None:
        return None
    return int(round(numeric))


def _stored_error_text(value, fallback='', max_chars=KEY_PROBE_ERROR_TEXT_MAX_CHARS):
    text = str(value or '').strip() or str(fallback or '').strip()
    if not text:
        return ''
    text = ' '.join(text.split())
    return text[:max(1, int(max_chars or KEY_PROBE_ERROR_TEXT_MAX_CHARS))]


def _stored_telegram_reason_code(value):
    code = str(value or '').strip().lower()
    return code if code in TELEGRAM_REASON_CODES else 'unknown'


def _stored_telegram_source(value, verification_kind):
    source = str(value or '').strip().lower()
    if source in TELEGRAM_PROBE_SOURCES:
        return source
    return 'screening' if verification_kind == PROBE_VERIFICATION_SCREENING else 'runtime'


def youtube_quality_score(
    *,
    yt_ok=None,
    yt_latency_ms=None,
    googlevideo_latency_ms=None,
    googlevideo_ok=None,
    yt_error_rate=None,
    yt_stability='',
    yt_throughput_mbps=None,
    stable_latency_ms=YOUTUBE_QUALITY_DEFAULT_STABLE_LATENCY_MS,
    fast_latency_ms=YOUTUBE_QUALITY_DEFAULT_FAST_LATENCY_MS,
    min_1600p_mbps=YOUTUBE_QUALITY_DEFAULT_1600P_MBPS,
    min_4k_mbps=YOUTUBE_QUALITY_DEFAULT_4K_MBPS,
):
    if yt_ok is not True:
        return {'yt_score': 0 if yt_ok is False else 20, 'yt_quality': '', 'yt_stream_tier': ''}
    stability = str(yt_stability or '').strip().lower()
    if stability == 'fail' or (googlevideo_ok is False and stability != 'unstable'):
        return {'yt_score': 0, 'yt_quality': '', 'yt_stream_tier': ''}

    stable_latency_ms = max(1, _stored_int(stable_latency_ms) or YOUTUBE_QUALITY_DEFAULT_STABLE_LATENCY_MS)
    fast_latency_ms = max(1, _stored_int(fast_latency_ms) or YOUTUBE_QUALITY_DEFAULT_FAST_LATENCY_MS)
    min_1600p_mbps = max(0.1, _stored_float(min_1600p_mbps) or YOUTUBE_QUALITY_DEFAULT_1600P_MBPS)
    min_4k_mbps = max(min_1600p_mbps, _stored_float(min_4k_mbps) or YOUTUBE_QUALITY_DEFAULT_4K_MBPS)
    error_rate = _stored_float(yt_error_rate, digits=3) or 0.0

    latencies = [
        value for value in (
            _stored_int(yt_latency_ms),
            _stored_int(googlevideo_latency_ms),
        )
        if value is not None
    ]
    max_latency = max(latencies) if latencies else None
    throughput = _stored_float(yt_throughput_mbps)

    score = 45
    if max_latency is None:
        score += 5
    elif max_latency <= fast_latency_ms:
        score += 25
    elif max_latency <= stable_latency_ms:
        score += 17
    else:
        score += max(0, 12 - int((max_latency - stable_latency_ms) / 500.0))

    stream_tier = ''
    if throughput is None:
        score += 5
    elif throughput >= min_4k_mbps:
        score += 30
        stream_tier = '4k'
    elif throughput >= min_1600p_mbps:
        score += 22
        stream_tier = '1600p'
    else:
        score += max(0, int((throughput / min_1600p_mbps) * 16))

    score = max(0, min(100, int(round(score))))
    quality = ''
    latency_is_fast = max_latency is None or max_latency <= fast_latency_ms
    latency_is_stable = max_latency is None or max_latency <= stable_latency_ms
    if throughput is not None:
        if throughput >= min_4k_mbps and latency_is_fast:
            quality = YOUTUBE_QUALITY_FAST
        elif throughput >= min_1600p_mbps and latency_is_stable:
            quality = YOUTUBE_QUALITY_STABLE
    if stability == 'unstable':
        score = max(0, min(55, score - max(18, int(round(error_rate * 100)))))
        quality = ''
    elif error_rate > 0:
        score = max(0, score - min(10, int(round(error_rate * 40))))
    return {'yt_score': score, 'yt_quality': quality, 'yt_stream_tier': stream_tier}


def probe_verification_kind(entry):
    """Return how the latest result was obtained, without trusting legacy cache data."""
    if not isinstance(entry, dict):
        return ''
    value = str(entry.get('last_probe_kind') or '').strip().lower()
    if value in (PROBE_VERIFICATION_SCREENING, PROBE_VERIFICATION_RUNTIME):
        return value
    return ''


def probe_runtime_confirmed_at(entry):
    if not isinstance(entry, dict):
        return 0.0
    try:
        return max(0.0, float(entry.get('runtime_confirmed_ts') or 0))
    except (TypeError, ValueError):
        return 0.0


def youtube_probe_effective_ok(entry):
    return youtube_probe_state(entry) in ('ok', 'warn')


def _set_entry_metric(entry, key, value, *, digits=2):
    stored = _stored_int(value) if digits == 0 else _stored_float(value, digits=digits)
    if stored is None:
        return False
    if entry.get(key) != stored:
        entry[key] = stored
        return True
    return False


def custom_checks_signature(custom_checks):
    normalized = []
    for check in custom_checks or []:
        if not isinstance(check, dict):
            continue
        check_id = str(check.get('id') or '').strip()
        if not check_id:
            continue
        raw_urls = check.get('urls') if isinstance(check.get('urls'), list) else [check.get('url', '')]
        urls = [str(url or '').strip() for url in raw_urls if str(url or '').strip()]
        normalized.append((check_id, tuple(urls)))
    payload = json.dumps(normalized, ensure_ascii=False, separators=(',', ':'))
    return hashlib.sha1(payload.encode('utf-8', errors='ignore')).hexdigest()


def _entry_timestamp(entry):
    try:
        return float((entry or {}).get('ts', 0))
    except (TypeError, ValueError):
        return 0


def probe_failure_label(message):
    """Classify explicit evidence only. An endpoint timeout cannot identify a bad key."""
    detail = str(message or '').lower()[:240]
    for tokens, label in (
        (('unsupported', 'not supported', 'не поддерживается'), 'Неподдерживаемый параметр'),
        (('parse error', 'invalid uri', 'invalid config'), 'Ошибка формата'),
        (('proxy_dns', 'server_dns'), 'DNS сервера'),
        (('target_dns', 'destination_dns'), 'DNS цели'),
        (('getaddrinfo', 'name resolution', 'resolve host'), 'Ошибка DNS'),
        (('certificate', 'sslerror', 'tls_error'), 'Ошибка TLS'),
        (('quic', 'udp timeout'), 'Ошибка UDP или QUIC'),
        (('connection refused', 'tcp reset'), 'Ошибка TCP'),
        (('timeout', 'timed out'), 'Истекло время проверки'),
        (('http_status', 'http 4', 'http 5'), 'Ответ HTTP'),
    ):
        if any(token in detail for token in tokens):
            return label
    return 'нет подтверждения'


def probe_diagnostics(entry, now=None, *, compact=False):
    """Only safe classifications and measured times. Never forward exception text."""
    entry = entry if isinstance(entry, dict) else {}
    now = time.time() if now is None else now

    def stamp(field):
        v = entry.get(field)
        return int(v) if type(v) in (int, float) and 0 < v <= now else 0

    source = entry.get('tg_source')
    if source not in ('screening', 'live_polling', 'runtime', 'runtime_confirm'):
        source = 'unknown'
    code = _stored_telegram_reason_code(entry.get('tg_error_code'))
    reason = {
        'connect_timeout': 'Тайм-аут подключения', 'read_timeout': 'Тайм-аут ответа',
        'timeout': 'Истекло время проверки', 'tls_error': 'Ошибка TLS',
        'http_status': 'Ответ HTTP', 'api_invalid': 'Некорректный ответ API',
    }.get(code, 'Причина не определена')
    tg, yt = stamp('tg_checked_ts'), stamp('yt_checked_ts')
    pair = stamp('pair_checked_ts')
    screening = stamp('screened_ts')
    last = max(stamp('tg_success_ts'), stamp('yt_success_ts'), stamp('runtime_confirmed_ts'))
    if compact:
        # Keep the 64 KiB Mini App response small. Format timestamps on the client.
        failure = reason if entry.get('tg_ok') is False else ''
        youtube = probe_failure_label(entry.get('yt_last_error')) if entry.get('yt_ok') is False else ''
        stale = []
        for ts, field in ((tg, 'tg_ok'), (yt, 'yt_ok')):
            ok = entry.get(field)
            stale.append(type(ok) is bool and (not ts or now - ts >= (
                KEY_PROBE_CACHE_TTL if ok else KEY_PROBE_FAILURE_TTL)))
        return [source, pair, last, yt, screening, failure, youtube, *stale, bool(entry.get('timeout'))]
    text = []
    if source == 'live_polling':
        text.append('Опрос Telegram')
    elif source == 'screening':
        text.append('Проверка пула')
    elif source != 'unknown':
        text.append('Проверка маршрута')
    def when(t):
        return time.strftime('%d.%m %H:%M', time.localtime(t))
    if pair:
        text.append('Оба сервиса ' + when(pair))
    if screening and screening != pair:
        text.append('Пул ' + when(screening))
    if last:
        text.append('Последний успех ' + when(last))
    if entry.get('timeout'):
        text.append('Истекло время проверки')
    for field, ts, name in (('tg_ok', tg, 'Telegram'), ('yt_ok', yt, 'YouTube')):
        ok = entry.get(field)
        if type(ok) is not bool:
            continue
        if not ts or now - ts >= (KEY_PROBE_CACHE_TTL if ok else KEY_PROBE_FAILURE_TTL):
            text.append(name + (' — прошлый результат' if ts else ' — время неизвестно'))
        if not ok and not entry.get('timeout'):
            failure = reason if field == 'tg_ok' else probe_failure_label(entry.get('yt_last_error'))
            text.append(name + ' — ' + failure)
    return dict(pair_ts=pair, last_success_ts=last, yt_checked_ts=yt,
                probe_note=' · '.join(text))


def key_probe_age_seconds(entry, now=None):
    timestamp = _entry_timestamp(entry)
    if not timestamp:
        return None
    return max(0, int((time.time() if now is None else now) - timestamp))


def _last_probe_result_state(value):
    value = _stored_probe_value(value)
    if value is None:
        return 'unknown'
    return 'ok' if value else 'fail'


def probe_result_state(entry, value, now=None):
    """Return the last completed result; its age is scheduler-only metadata."""
    return _last_probe_result_state(value)


def custom_probe_result_state(entry, value, now=None):
    """Return the last completed custom-service result until the next check."""
    return _last_probe_result_state(value)


def _skip_recent_success_downgrade(entry, field, value, now, previous_ts):
    return (
        value is False and
        previous_ts and
        now - previous_ts < KEY_PROBE_SUCCESS_DOWNGRADE_GRACE and
        entry.get(field) is True
    )


def update_key_probe_cache_entry(
    cache,
    proto,
    key_value,
    key_id=None,
    tg_ok=None,
    yt_ok=None,
    custom=None,
    *,
    now=None,
    min_write_interval=0,
    custom_checks=None,
    timeout=False,
    timeout_reason='',
    tg_latency_ms=None,
    tg_error_code=None,
    tg_source='',
    yt_latency_ms=None,
    googlevideo_latency_ms=None,
    yt_home_ok=None,
    yt_watch_ok=None,
    yt_short_ok=None,
    yt_bootstrap_ok=None,
    googlevideo_ok=None,
    yt_error_rate=None,
    yt_last_error='',
    yt_stability=None,
    yt_first_load_ms=None,
    yt_throughput_mbps=None,
    yt_score=None,
    yt_quality=None,
    yt_stream_tier=None,
    quality_error='',
    yt_quality_error='',
    yt_endpoint_results=None,
    stable_latency_ms=YOUTUBE_QUALITY_DEFAULT_STABLE_LATENCY_MS,
    fast_latency_ms=YOUTUBE_QUALITY_DEFAULT_FAST_LATENCY_MS,
    min_1600p_mbps=YOUTUBE_QUALITY_DEFAULT_1600P_MBPS,
    min_4k_mbps=YOUTUBE_QUALITY_DEFAULT_4K_MBPS,
    allow_recent_success_downgrade=False,
    verification_kind=PROBE_VERIFICATION_RUNTIME,
):
    # Accept records queued by older workers; persist only the canonical name.
    quality_error = quality_error or yt_quality_error
    cache = cache if isinstance(cache, dict) else {}
    key_id = str(key_id or hash_key(key_value))
    entry = cache.get(key_id, {})
    if not isinstance(entry, dict):
        entry = {}
    else:
        entry = dict(entry)

    now = time.time() if now is None else now
    previous_ts = _entry_timestamp(entry)
    if previous_ts and now < previous_ts:
        return False
    changed = False
    if isinstance(yt_endpoint_results, list):
        points = []
        for point in yt_endpoint_results[:16]:
            if not isinstance(point, dict):
                continue
            kind = str(point.get('kind') or '')
            if kind not in ('primary', 'home', 'watch', 'short', 'bootstrap', 'googlevideo', 'other'):
                continue
            points.append({'kind': kind, 'ok': point.get('ok') is True,
                           'latency_ms': max(0, min(600000, _stored_int(point.get('latency_ms')) or 0)),
                           'error': point.get('error') if point.get('error') in ('', 'unstable', 'unreachable') else 'unreachable'})
        if entry.get('yt_endpoint_results') != points:
            entry['yt_endpoint_results'] = points
            changed = True
    skipped_downgrade = False
    telegram_update_applied = False
    telegram_state_changed = False
    if entry.get('schema') != KEY_PROBE_CACHE_SCHEMA_VERSION:
        entry['schema'] = KEY_PROBE_CACHE_SCHEMA_VERSION
        changed = True
    if entry.get('proto') != proto:
        entry['proto'] = proto
        changed = True
    has_probe_value = (
        tg_ok is not None or yt_ok is not None or custom is not None or
        tg_latency_ms is not None or yt_latency_ms is not None or
        googlevideo_latency_ms is not None or yt_throughput_mbps is not None or
        yt_home_ok is not None or yt_watch_ok is not None or yt_short_ok is not None or
        yt_bootstrap_ok is not None or googlevideo_ok is not None or
        yt_error_rate is not None or bool(yt_last_error) or yt_stability is not None or
        yt_first_load_ms is not None or
        yt_score is not None or yt_quality is not None or yt_stream_tier is not None or
        bool(quality_error)
    )
    normalized_verification_kind = str(verification_kind or '').strip().lower()
    if normalized_verification_kind not in (PROBE_VERIFICATION_SCREENING, PROBE_VERIFICATION_RUNTIME):
        normalized_verification_kind = PROBE_VERIFICATION_RUNTIME
    timeout = bool(timeout)
    if timeout:
        reason = _stored_error_text(timeout_reason, fallback='timeout')
        if entry.get('timeout') is not True:
            entry['timeout'] = True
            changed = True
        if entry.get('timeout_reason') != reason:
            entry['timeout_reason'] = reason
            changed = True
    elif has_probe_value:
        for marker in ('timeout', 'timeout_reason'):
            if marker in entry:
                entry.pop(marker, None)
                changed = True

    if tg_ok is not None:
        value = _stored_probe_value(tg_ok)
        if (
            not allow_recent_success_downgrade and
            _skip_recent_success_downgrade(entry, 'tg_ok', value, now, previous_ts)
        ):
            skipped_downgrade = True
        else:
            telegram_update_applied = True
            if 'tg_ok' not in entry or entry.get('tg_ok') is not value:
                entry['tg_ok'] = value
                changed = True
                telegram_state_changed = True
            source = _stored_telegram_source(tg_source, normalized_verification_kind)
            if entry.get('tg_source') != source:
                entry['tg_source'] = source
                changed = True
                telegram_state_changed = True
            if value is True:
                if 'tg_error_code' in entry:
                    entry.pop('tg_error_code', None)
                    changed = True
                    telegram_state_changed = True
            else:
                reason_code = _stored_telegram_reason_code(tg_error_code)
                if entry.get('tg_error_code') != reason_code:
                    entry['tg_error_code'] = reason_code
                    changed = True
                    telegram_state_changed = True
            if (
                telegram_state_changed or not previous_ts or
                now - previous_ts >= float(min_write_interval or 0)
            ) and entry.get('tg_checked_ts') != now:
                entry['tg_checked_ts'] = now
                changed = True
        if telegram_update_applied and value is not True and tg_latency_ms is None and 'tg_latency_ms' in entry:
            entry.pop('tg_latency_ms', None)
            changed = True
    if yt_ok is not None:
        value = _stored_probe_value(yt_ok)
        if (
            not allow_recent_success_downgrade and
            _skip_recent_success_downgrade(entry, 'yt_ok', value, now, previous_ts)
        ):
            skipped_downgrade = True
        elif 'yt_ok' not in entry or entry.get('yt_ok') is not value:
            entry['yt_ok'] = value
            changed = True
    allow_quality_update = not (skipped_downgrade and yt_ok is False)
    if allow_quality_update:
        changed = _set_entry_metric(entry, 'tg_latency_ms', tg_latency_ms, digits=0) or changed
        changed = _set_entry_metric(entry, 'yt_latency_ms', yt_latency_ms, digits=0) or changed
        changed = _set_entry_metric(entry, 'googlevideo_latency_ms', googlevideo_latency_ms, digits=0) or changed
        changed = _set_entry_metric(entry, 'yt_first_load_ms', yt_first_load_ms, digits=0) or changed
        changed = _set_entry_metric(entry, 'yt_error_rate', yt_error_rate, digits=3) or changed
        for field_name, field_value in (
            ('yt_home_ok', yt_home_ok),
            ('yt_watch_ok', yt_watch_ok),
            ('yt_short_ok', yt_short_ok),
            ('yt_bootstrap_ok', yt_bootstrap_ok),
            ('googlevideo_ok', googlevideo_ok),
        ):
            if field_value is not None:
                value = _stored_probe_value(field_value)
                if entry.get(field_name) is not value:
                    entry[field_name] = value
                    changed = True
        if yt_stability is not None:
            stability_value = str(yt_stability or '').strip().lower()
            if stability_value not in ('stable', 'unstable', 'partial', 'fail'):
                stability_value = ''
            if entry.get('yt_stability', '') != stability_value:
                if stability_value:
                    entry['yt_stability'] = stability_value
                else:
                    entry.pop('yt_stability', None)
                changed = True
        if yt_last_error:
            error_value = _stored_error_text(yt_last_error)
            if entry.get('yt_last_error') != error_value:
                entry['yt_last_error'] = error_value
                changed = True
        elif has_probe_value and entry.get('yt_last_error') and yt_ok is True:
            entry.pop('yt_last_error', None)
            changed = True
        throughput_measured = yt_throughput_mbps is not None
        changed = _set_entry_metric(entry, 'yt_throughput_mbps', yt_throughput_mbps, digits=2) or changed
        if throughput_measured and entry.get('yt_throughput_ts') != now:
            entry['yt_throughput_ts'] = now
            changed = True
        if (
            not throughput_measured and
            (yt_ok is not None or yt_latency_ms is not None or googlevideo_latency_ms is not None or quality_error) and
            yt_score is None and yt_quality is None and yt_stream_tier is None
        ):
            for marker in ('yt_throughput_mbps', 'yt_throughput_ts', 'yt_quality', 'yt_stream_tier'):
                if marker in entry:
                    entry.pop(marker, None)
                    changed = True
        if (
            yt_score is None and yt_quality is None and yt_stream_tier is None and
            (
                yt_ok is not None or yt_latency_ms is not None or googlevideo_latency_ms is not None or
                yt_throughput_mbps is not None or yt_error_rate is not None or yt_stability is not None or
                googlevideo_ok is not None
            )
        ):
            inferred = youtube_quality_score(
                yt_ok=entry.get('yt_ok') if yt_ok is None else _stored_probe_value(yt_ok),
                yt_latency_ms=entry.get('yt_latency_ms'),
                googlevideo_latency_ms=entry.get('googlevideo_latency_ms'),
                googlevideo_ok=entry.get('googlevideo_ok'),
                yt_error_rate=entry.get('yt_error_rate'),
                yt_stability=entry.get('yt_stability'),
                yt_throughput_mbps=entry.get('yt_throughput_mbps'),
                stable_latency_ms=stable_latency_ms,
                fast_latency_ms=fast_latency_ms,
                min_1600p_mbps=min_1600p_mbps,
                min_4k_mbps=min_4k_mbps,
            )
            yt_score = inferred.get('yt_score')
            yt_quality = inferred.get('yt_quality')
            yt_stream_tier = inferred.get('yt_stream_tier')
        score_value = _stored_int(yt_score)
        if score_value is not None:
            score_value = max(0, min(100, score_value))
            if entry.get('yt_score') != score_value:
                entry['yt_score'] = score_value
                changed = True
        if yt_quality is not None:
            quality_value = str(yt_quality or '').strip().lower()
            if quality_value not in (YOUTUBE_QUALITY_STABLE, YOUTUBE_QUALITY_FAST):
                quality_value = ''
            if entry.get('yt_quality', '') != quality_value:
                if quality_value:
                    entry['yt_quality'] = quality_value
                else:
                    entry.pop('yt_quality', None)
                changed = True
        if yt_stream_tier is not None:
            tier_value = str(yt_stream_tier or '').strip().lower()
            if tier_value not in ('1600p', '4k'):
                tier_value = ''
            if entry.get('yt_stream_tier', '') != tier_value:
                if tier_value:
                    entry['yt_stream_tier'] = tier_value
                else:
                    entry.pop('yt_stream_tier', None)
                changed = True
        if quality_error:
            error_value = _stored_error_text(quality_error)
            if entry.get('quality_error') != error_value:
                entry['quality_error'] = error_value
                changed = True
        elif has_probe_value and entry.get('quality_error'):
            entry.pop('quality_error', None)
            changed = True
    custom_downgrade_skipped = False
    if custom is not None:
        existing_custom = entry.get('custom', {})
        if not isinstance(existing_custom, dict):
            existing_custom = {}
        else:
            existing_custom = dict(existing_custom)
        for check_id, ok in (custom or {}).items():
            check_key = str(check_id)
            value = _stored_probe_value(ok)
            previous_custom_ts = (entry.get('custom_times') or {}).get(check_key, entry.get('custom_ts') or 0)
            if (
                not allow_recent_success_downgrade and
                value is False and
                previous_custom_ts and
                now - previous_custom_ts < KEY_PROBE_SUCCESS_DOWNGRADE_GRACE and
                existing_custom.get(check_key) is True
            ):
                skipped_downgrade = True
                custom_downgrade_skipped = True
                continue
            if check_key not in existing_custom or existing_custom.get(check_key) is not value:
                existing_custom[check_key] = value
                changed = True
            stamps = dict(entry.get('custom_times') or {})
            stamps[check_key] = now
            entry['custom_times'] = stamps
            if custom_checks is not None:
                from failover_services import check_signature
                matching = next((item for item in custom_checks if item.get('id') == check_key), None)
                if matching is not None:
                    signatures = dict(entry.get('custom_signatures') or {})
                    signatures[check_key] = check_signature(matching)
                    entry['custom_signatures'] = signatures
            changed = True
        if entry.get('custom') != existing_custom:
            entry['custom'] = existing_custom
            changed = True
        if not custom_downgrade_skipped and entry.get('custom_ts') != now:
            entry['custom_ts'] = now
            changed = True
        if custom_checks is not None:
            signature = custom_checks_signature(custom_checks)
            if entry.get('custom_sig') != signature:
                entry['custom_sig'] = signature
                changed = True

    may_refresh = (
        changed or not previous_ts or now - previous_ts >= float(min_write_interval or 0)
    )
    if (timeout or has_probe_value) and may_refresh and (not skipped_downgrade or changed):
        # A Telegram poll must never renew a YouTube result (or the other way round).
        if yt_ok is not None and allow_quality_update:
            entry['yt_checked_ts'] = now
        if tg_ok is True and telegram_update_applied:
            entry['tg_success_ts'] = now
        if yt_ok is True and allow_quality_update:
            entry['yt_success_ts'] = now
        if tg_ok is not None and telegram_update_applied and yt_ok is not None and allow_quality_update:
            entry['pair_checked_ts'] = now
        if entry.get('last_probe_kind') != normalized_verification_kind:
            entry['last_probe_kind'] = normalized_verification_kind
            changed = True
        if normalized_verification_kind == PROBE_VERIFICATION_SCREENING:
            if entry.get('screened_ts') != now:
                entry['screened_ts'] = now
                changed = True
        else:
            if entry.get('runtime_checked_ts') != now:
                entry['runtime_checked_ts'] = now
                changed = True
            if tg_ok is True or yt_ok is True:
                if entry.get('runtime_confirmed_ts') != now:
                    entry['runtime_confirmed_ts'] = now
                    changed = True

    if (not skipped_downgrade or changed) and may_refresh:
        entry['ts'] = now
        changed = True

    if changed:
        cache[key_id] = entry
    return changed


class KeyProbeBatchRecorder:
    def __init__(self, *, flush_every=5, flush_interval=2.0):
        self.flush_every = max(1, int(flush_every or 1))
        self.flush_interval = max(0.1, float(flush_interval or 0.1))
        self._pending = []
        self._last_flush = time.time()
        self._lock = threading.Lock()

    def record(
        self,
        proto,
        key_value,
        tg_ok=None,
        yt_ok=None,
        custom=None,
        custom_checks=None,
        timeout=False,
        timeout_reason='',
        **quality_kwargs,
    ):
        should_flush = False
        with self._lock:
            if len(self._pending) >= max(32, 2 * self.flush_every):
                raise BufferError('Probe storage is unavailable, retry the pending batch first')
            self._pending.append((
                proto,
                key_value,
                tg_ok,
                yt_ok,
                custom,
                custom_checks,
                bool(timeout),
                timeout_reason,
                dict(quality_kwargs),
                time.time(),
            ))
            if len(self._pending) >= self.flush_every or time.time() - self._last_flush >= self.flush_interval:
                should_flush = True
        if should_flush:
            self.flush()

    def flush(self):
        # Keep a batch until its transaction commits. A failed lock, fsync or
        # replace must leave it available for retry in the original order.
        with self._lock:
            pending = self._pending
            if not pending:
                return False
            with key_probe_cache_transaction():
                cache = load_key_probe_cache()
                changed = False
                for proto, key_value, tg_ok, yt_ok, custom, custom_checks, timeout, timeout_reason, quality_kwargs, ts in pending:
                    changed = update_key_probe_cache_entry(
                        cache,
                        proto,
                        key_value,
                        tg_ok=tg_ok,
                        yt_ok=yt_ok,
                        custom=custom,
                        now=ts,
                        min_write_interval=0,
                        custom_checks=custom_checks,
                        timeout=timeout,
                        timeout_reason=timeout_reason,
                        **(quality_kwargs or {}),
                    ) or changed
                if changed:
                    save_key_probe_cache(cache)
            self._pending = []
            self._last_flush = time.time()
            return True


def forget_key_probes(key_values):
    removed = 0
    with key_probe_cache_transaction():
        cache = load_key_probe_cache()
        for key_value in key_values or []:
            key_id = hash_key(key_value)
            if key_id in cache:
                removed += 1
                cache.pop(key_id, None)
        if removed:
            save_key_probe_cache(cache)
    return removed


def record_key_probe(
    proto,
    key_value,
    tg_ok=None,
    yt_ok=None,
    custom=None,
    *,
    min_write_interval=KEY_PROBE_MIN_WRITE_INTERVAL,
    custom_checks=None,
    timeout=False,
    timeout_reason='',
    allow_recent_success_downgrade=False,
    **quality_kwargs,
):
    with key_probe_cache_transaction():
        cache = load_key_probe_cache()
        changed = update_key_probe_cache_entry(
            cache,
            proto,
            key_value,
            tg_ok=tg_ok,
            yt_ok=yt_ok,
            custom=custom,
            min_write_interval=min_write_interval,
            custom_checks=custom_checks,
            timeout=timeout,
            timeout_reason=timeout_reason,
            allow_recent_success_downgrade=allow_recent_success_downgrade,
            **quality_kwargs,
        )
        if changed:
            save_key_probe_cache(cache)
        return changed


def key_probe_is_fresh(entry, now=None, custom_checks=None):
    if not isinstance(entry, dict):
        return False
    if entry.get('schema') != KEY_PROBE_CACHE_SCHEMA_VERSION:
        return False
    try:
        ts = float(entry.get('ts', 0))
    except (TypeError, ValueError):
        return False
    age = (now or time.time()) - ts
    if age >= KEY_PROBE_CACHE_TTL:
        return False
    if entry.get('timeout'):
        return False
    if (
        age >= KEY_PROBE_FAILURE_TTL and
        (
            entry.get('tg_ok') is False or
            youtube_probe_state(entry) == 'fail' or
            any(value is False for value in (entry.get('custom') or {}).values())
        )
    ):
        return False
    custom_checks = custom_checks or []
    if custom_checks:
        custom = entry.get('custom', {})
        if not isinstance(custom, dict):
            return False
        if entry.get('custom_sig') != custom_checks_signature(custom_checks):
            return False
        return all(check.get('id') in custom for check in custom_checks)
    return True
